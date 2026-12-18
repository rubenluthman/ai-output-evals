"""Review records: an append-only log of what each layer of a layered AI review found and what a person decided.

Standard library only. The format ``ai-output-evals-review-1`` is defined in docs/reviews.md and the
choice to keep records instead of runs in D-009. The functions here write and check records, draw the
audit samples and build the blind questions; the commands are ``ai-output-evals reviews ...``.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import random
import re
import subprocess
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

SCHEMA = "ai-output-evals-review-1"
QUESTIONS_SCHEMA = "ai-output-evals-review-questions-1"
RECORDS_FILE = "records.jsonl"
SEEDS_FILE = "seeds.jsonl"
SEED_KINDS = ("seed", "cleared")
KINDS = ("setup", "wave", "review", "finding", "judgment", "verdict", "defect", "fix", "audit", "batch", "retract")
CONFIDENCE_KINDS = ("probability", "stated", "rerun_agreement", "swap_agreement", "family_agreement", "none")
SOURCES = ("surfaced", "dropped_sample", "unflagged_sample", "seed", "repeat")
PLACE = ("master", "features", "text", "place_note", "location")


class ReviewsError(Exception):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- field types: (what an error says it must be, test) -------------------------------------------

def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_iso(v):
    try:
        d = datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return False
    return d.tzinfo is not None and d.utcoffset() == timedelta(0)


def _enum(*values):
    return (f"one of {', '.join(values)}", lambda v: isinstance(v, str) and v in values)


STR = ("a non-empty string", lambda v: isinstance(v, str) and v != "")
TEXT = ("a string", lambda v: isinstance(v, str))
INT = ("an integer", _is_int)
POS = ("an integer of 1 or more", lambda v: _is_int(v) and v >= 1)
NUM0 = ("a number of 0 or more", lambda v: _is_num(v) and v >= 0)
UNIT = ("a number from 0 to 1", lambda v: _is_num(v) and 0 <= v <= 1)
BOOL = ("true or false", lambda v: isinstance(v, bool))
SHA = ("a SHA-256 in lowercase hex", lambda v: isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v) is not None)
ISO = ("a UTC time such as 2026-01-01T00:00:00Z", _is_iso)
OBJ = ("an object", lambda v: isinstance(v, dict))
STRS = ("a list of non-empty strings", lambda v: isinstance(v, list) and all(isinstance(x, str) and x for x in v))
HASHED = ("an object with file and sha256", lambda v: isinstance(v, dict) and STR[1](v.get("file")) and SHA[1](v.get("sha256")))
SHAMAP = ("an object from path to SHA-256", lambda v: isinstance(v, dict) and all(SHA[1](x) for x in v.values()))
CONDITIONS = {
    "question_form": _enum("absolute", "pairwise"),
    "presentation_order": STR,
    "evidence_form": _enum("full", "crop", "text_only"),
    "evidence_condition": _enum("findings_only", "new_evidence"),
    "sees_earlier": BOOL,
}
ACTION = _enum("fix", "roadmap", "hold", "none")
CONF_KIND = _enum(*CONFIDENCE_KINDS)

SPEC: dict[str, tuple[dict, dict]] = {
    "setup": (
        {"layers": ("a list of layers", lambda v: isinstance(v, list) and bool(v)),
         "categories": ("a list of categories", lambda v: isinstance(v, list) and bool(v)),
         "paths_relative_to": STR, "item_form": STR, "vocabulary_version": STR, "location_form": STR,
         "seeds": BOOL, "dataset": _enum("development", "pilot", "final")},
        {"item_aliases": HASHED},
    ),
    "wave": (
        {"variants": ("a list of variants", lambda v: isinstance(v, list) and bool(v)), "seed": INT,
         "vocabulary_version": STR, "drop_rate": UNIT, "unflagged_rate": UNIT, "repeat_rate": UNIT},
        {"analysis_plan": HASHED, "field_map": ("an object with version and sha256", lambda v: isinstance(v, dict) and STR[1](v.get("version")) and SHA[1](v.get("sha256")))},
    ),
    "review": (
        {"wave": STR, "layer": STR, "variant": STR, "subject": STR, "round": POS, "covers": STRS, "model": STR, "settings": OBJ},
        {"arm": STR, "rerun": POS, "reconstructed": BOOL, "commit": STR, "base_commit": STR, "tree": STR, "scope": STRS,
         "scope_file": STR, "scope_sha256": SHA, "masters": STRS, "prompt_sha256": SHA, "prompt_file": STR,
         "inputs": SHAMAP, "duration_s": NUM0, "cost_usd": NUM0, **CONDITIONS},
    ),
    "finding": (
        {"review": STR, "item": STR, "location": TEXT, "category": STR, "confidence": UNIT, "confidence_kind": CONF_KIND},
        {"master": TEXT, "features": TEXT, "text": TEXT, "place_note": TEXT, "key": STR, "source": STR, "claim": TEXT,
         "measure_name": STR, "measure_value": ("a number", _is_num), "measure_unit": STR, "measure_limit": ("a number", _is_num),
         "evidence": SHAMAP},
    ),
    "judgment": (
        {"review": STR, "finding": STR, "call": _enum("keep", "drop", "merge"), "reason": STR},
        {"into": STR, "action": ACTION, "confidence": UNIT, "confidence_kind": CONF_KIND},
    ),
    "verdict": (
        {"call": _enum("defect", "fine", "unsure"), "flags_shown": BOOL, "picked_at": ISO},
        {"finding": STR, "item": STR, "basis": _enum("objective", "taste"), "revises": STR, "rater": STR, "action": ACTION,
         "choices_file": ("an object with file, sha256 and question", lambda v: HASHED[1](v) and STR[1](v.get("question"))),
         "batch": STR, "repeat_of": STR, "time_open_ms": NUM0, "note": TEXT, "subject": STR, "round": POS},
    ),
    "defect": (
        {"subject": STR, "item": STR, "location": TEXT, "category": STR, "found_by": STR},
        {"master": TEXT, "features": TEXT, "text": TEXT, "key": STR, "introduced_in": STR, "fixed_in": STR, "matches": STR,
         "seen_by": STRS, "refs": STRS, "reconstructed": BOOL},
    ),
    "fix": ({"target": STR, "fixed_in": STR}, {"introduced_in": STR}),
    "audit": (
        {"subject": STR, "of": _enum("dropped", "unflagged"), "rate": ("a number above 0 and up to 1", lambda v: _is_num(v) and 0 < v <= 1),
         "min": ("an integer of 0 or more", lambda v: _is_int(v) and v >= 0), "seed": INT, "population": STRS, "drawn": STRS},
        {"round": POS, "stratum": STR, "reconstructed": BOOL},
    ),
    "batch": (
        {"round": POS, "subject": STR, "seed": INT, "questions": OBJ, "questions_sha256": SHA},
        {},
    ),
    "retract": ({"target": STR}, {}),
    "seed": (
        {"wave": STR, "item": STR, "seed_kind": _enum("defect", "clean", "false_flag"), "size_class": STR,
         "files": ("a list of {path, before_sha256, after_sha256}", lambda v: isinstance(v, list) and all(
             isinstance(f, dict) and STR[1](f.get("path")) and SHA[1](f.get("before_sha256")) and SHA[1](f.get("after_sha256")) for f in v))},
        {"category": STR, "location": TEXT, "magnitude": ("a number", _is_num), "unit": STR, "key": STR},
    ),
    "cleared": ({"seed": STR}, {}),
}
PIPED = {"finding": ("item", "category", "location"), "defect": ("item", "category", "location"), "seed": ("item", "category", "location")}


# --- state: the records read so far ----------------------------------------------------------------

@dataclass
class State:
    records: list = field(default_factory=list)
    by_id: dict = field(default_factory=dict)
    setup: dict | None = None
    superseded: set = field(default_factory=set)
    retracted: set = field(default_factory=set)

    def add(self, rec: dict) -> None:
        self.records.append(rec)
        self.by_id[rec["id"]] = rec
        if rec["kind"] == "setup":
            self.setup = rec
        if rec.get("supersedes"):
            self.superseded.add(rec["supersedes"])
        if rec["kind"] == "retract":
            self.retracted.add(rec["target"])

    def live(self, kind: str) -> list:
        gone = self.superseded | self.retracted
        return [r for r in self.records if r["kind"] == kind and r["id"] not in gone]

    def layers(self) -> dict:
        return {x["name"]: x for x in self.setup["layers"]}

    def categories(self) -> dict:
        return {x["name"]: x for x in self.setup["categories"]}


@dataclass
class Ctx:
    root: str | None = None  # where paths inside records start; the setup's value when None
    strict: bool = False  # `check` wants every named file; `append` skips one it cannot find
    all_ids: set = field(default_factory=set)
    cache: dict = field(default_factory=dict)
    plan_changes: list = field(default_factory=list)


def _root(st, ctx) -> str:
    return ctx.root or st.setup["paths_relative_to"]


def _read_hashed(root, name, sha, ctx, what) -> bytes | None:
    path = Path(root) / name
    if not path.is_file():
        if ctx.strict:
            raise ReviewsError(f"{what} {name} not found under {root}")
        return None
    data = path.read_bytes()
    if _sha256(data) != sha:
        raise ReviewsError(f"{what} {name} no longer matches its SHA-256")
    return data


def _aliases(st, ctx) -> dict:
    spec = (st.setup or {}).get("item_aliases")
    if not spec:
        return {}
    key = (spec["file"], spec["sha256"])
    if key not in ctx.cache:
        data = _read_hashed(_root(st, ctx), spec["file"], spec["sha256"], ctx, "item_aliases file")
        try:
            table = json.loads(data) if data is not None else {}
        except ValueError as e:
            raise ReviewsError(f"item_aliases file {spec['file']} is not JSON: {e}") from e
        if not (isinstance(table, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in table.items())):
            raise ReviewsError(f"item_aliases file {spec['file']} must map names to names")
        ctx.cache[key] = table
    return ctx.cache[key]


def _item(item, st, ctx, what="item") -> None:
    table = _aliases(st, ctx)
    if item in table:
        raise ReviewsError(f"{what} {item!r} is an alias; write {table[item]!r}")


def key_of(rec: dict) -> str:
    return f"{rec['item']}|{rec['category']}|{rec['location']}"


# --- validation of one record ----------------------------------------------------------------------

def _fields(rec, kind, req, opt) -> None:
    for name, (desc, ok) in req.items():
        if name not in rec:
            raise ReviewsError(f"{kind} needs {name}")
        if not ok(rec[name]):
            if name == "confidence" and rec[name] is None and kind == "finding":
                continue  # a layer may give no number; its confidence_kind is then none
            raise ReviewsError(f"{kind} {name} must be {desc}")
    for name, (desc, ok) in opt.items():
        if rec.get(name) is not None and not ok(rec[name]):
            raise ReviewsError(f"{kind} {name} must be {desc}")


def _known(st, ref, kind, what) -> dict:
    rec = st.by_id.get(ref)
    if rec is None:
        raise ReviewsError(f"{what} {ref!r} is not a record in this folder")
    if rec["kind"] != kind:
        raise ReviewsError(f"{what} {ref!r} is a {rec['kind']}, not a {kind}")
    return rec


def validate(rec, st: State, ctx: Ctx) -> None:
    """Raise ReviewsError unless ``rec`` is a whole record that fits the records before it."""
    if not isinstance(rec, dict):
        raise ReviewsError("a record must be a JSON object")
    if rec.get("schema") != SCHEMA:
        raise ReviewsError(f"schema must be {SCHEMA!r}, not {rec.get('schema')!r}")
    kind = rec.get("kind")
    if kind not in KINDS + SEED_KINDS:
        raise ReviewsError(f"unknown kind {kind!r}")
    for name, typ in (("id", STR), ("at", ISO)):
        if not typ[1](rec.get(name)):
            raise ReviewsError(f"{kind} {name} must be {typ[0]}")
    if rec["id"] in st.by_id:
        raise ReviewsError(f"duplicate id {rec['id']!r}")
    if rec.get("supersedes") is not None:
        if not STR[1](rec["supersedes"]) or not STR[1](rec.get("reason")):
            raise ReviewsError(f"a record that supersedes another needs supersedes and a reason")
        if rec["supersedes"] not in ctx.all_ids:
            raise ReviewsError(f"supersedes {rec['supersedes']!r} is not a record in this folder")
    req, opt = SPEC[kind]
    _fields(rec, kind, req, opt)
    for name in PIPED.get(kind, ()):
        if "|" in str(rec.get(name, "")):
            raise ReviewsError(f"{kind} {name} {rec[name]!r} holds '|', which joins the key")
    if rec.get("key") not in (None, key_of(rec) if kind in PIPED and all(n in rec for n in PIPED[kind]) else None):
        raise ReviewsError(f"{kind} key {rec['key']!r} is not item|category|location")
    if kind not in ("setup", *SEED_KINDS) and st.setup is None:
        raise ReviewsError(f"{kind} comes before any setup record")
    globals()[f"_v_{kind}"](rec, st, ctx)


def _v_setup(rec, st, ctx):
    names, ranks = set(), set()
    for layer in rec["layers"]:
        if not (isinstance(layer, dict) and STR[1](layer.get("name")) and _is_int(layer.get("rank"))
                and isinstance(layer.get("confidence_kinds"), list) and all(k in CONFIDENCE_KINDS for k in layer["confidence_kinds"])):
            raise ReviewsError("each layer needs name, rank and confidence_kinds")
        if layer["name"] in names or layer["rank"] in ranks:
            raise ReviewsError(f"layer name or rank used twice: {layer['name']!r}")
        names.add(layer["name"])
        ranks.add(layer["rank"])
    cats = set()
    for c in rec["categories"]:
        if not (isinstance(c, dict) and STR[1](c.get("name")) and STR[1](c.get("definition")) and STR[1](c.get("threshold")) and BOOL[1](c.get("judgeable"))):
            raise ReviewsError("each category needs name, definition, threshold and judgeable")
        if "|" in c["name"] or c["name"] in cats:
            raise ReviewsError(f"category name unusable: {c['name']!r}")
        cats.add(c["name"])
    old = st.setup
    if old:
        if old["dataset"] != rec["dataset"]:
            raise ReviewsError("a later setup cannot change the dataset")
        new_layers = {x["name"]: x for x in rec["layers"]}
        for name, x in st.layers().items():
            n = new_layers.get(name)
            if n is None or n["rank"] != x["rank"] or not set(x["confidence_kinds"]) <= set(n["confidence_kinds"]):
                raise ReviewsError(f"a later setup cannot remove or change layer {name!r}")
        new_cats = {x["name"]: x for x in rec["categories"]}
        for name, x in st.categories().items():
            if new_cats.get(name) != x:
                raise ReviewsError(f"a later setup cannot remove or change category {name!r}")
    if rec.get("item_aliases"):
        spec = rec["item_aliases"]
        _read_hashed(ctx.root or rec["paths_relative_to"], spec["file"], spec["sha256"], ctx, "item_aliases file")


def _v_wave(rec, st, ctx):
    if rec["vocabulary_version"] != st.setup["vocabulary_version"]:
        raise ReviewsError("wave vocabulary_version differs from the setup's; write a new setup first")
    ids = set()
    for v in rec["variants"]:
        if not (isinstance(v, dict) and all(STR[1](v.get(n)) for n in ("id", "layer", "model")) and isinstance(v.get("settings"), dict)
                and STRS[1](v.get("covers")) and (v.get("prompt_sha256") is None or SHA[1](v["prompt_sha256"]))):
            raise ReviewsError("each variant needs id, layer, model, settings, covers and prompt_sha256 (or null)")
        for name, (desc, ok) in CONDITIONS.items():
            if v.get(name) is not None and not ok(v[name]):
                raise ReviewsError(f"variant {v['id']} {name} must be {desc}")
        if v["id"] in ids:
            raise ReviewsError(f"variant id used twice: {v['id']!r}")
        ids.add(v["id"])
        if v["layer"] not in st.layers():
            raise ReviewsError(f"variant {v['id']} names layer {v['layer']!r}, which the setup lacks")
        missing = set(v["covers"]) - set(st.categories())
        if missing:
            raise ReviewsError(f"variant {v['id']} covers categories the setup lacks: {sorted(missing)}")
    plan = rec.get("analysis_plan")
    if plan:
        try:
            _read_hashed(_root(st, ctx), plan["file"], plan["sha256"], ctx, "analysis_plan file")
        except ReviewsError as e:
            if not ctx.strict or "not found" in str(e):
                raise
            ctx.plan_changes.append((rec["id"], plan["file"]))


def _v_review(rec, st, ctx):
    wave = _known(st, rec["wave"], "wave", "wave")
    variant = next((v for v in wave["variants"] if v["id"] == rec["variant"]), None)
    if variant is None:
        raise ReviewsError(f"variant {rec['variant']!r} is not in wave {wave['id']!r}")
    if rec["layer"] not in st.layers():
        raise ReviewsError(f"layer {rec['layer']!r} is not in the setup")
    for name in ("layer", "model", "settings", "prompt_sha256", *CONDITIONS):
        if rec.get(name) != variant.get(name):
            raise ReviewsError(f"review {name} differs from variant {variant['id']!r} of wave {wave['id']!r}: start a new wave to change it")
    missing = set(rec["covers"]) - set(st.categories())
    if missing:
        raise ReviewsError(f"review covers categories the setup lacks: {sorted(missing)}")
    if not set(rec["covers"]) <= set(variant["covers"]):
        raise ReviewsError("review covers more than its wave variant")
    if (rec.get("commit") is None) == (rec.get("tree") is None) or (rec.get("tree") is None) != (rec.get("base_commit") is None):
        raise ReviewsError("a review names either commit, or base_commit with tree")
    if (rec.get("scope") is None) == (rec.get("scope_file") is None) or (rec.get("scope_file") is None) != (rec.get("scope_sha256") is None):
        raise ReviewsError("a review names either scope, or scope_file with scope_sha256")
    for item in rec.get("scope") or ():
        _item(item, st, ctx, "scope item")
    if rec.get("scope_file"):
        _read_hashed(_root(st, ctx), rec["scope_file"], rec["scope_sha256"], ctx, "scope_file")


def _layer_gives(st, review, rec) -> None:
    if rec["confidence_kind"] not in st.layers()[review["layer"]]["confidence_kinds"]:
        raise ReviewsError(f"layer {review['layer']!r} does not give confidence_kind {rec['confidence_kind']!r}")


def _v_finding(rec, st, ctx):
    review = _known(st, rec["review"], "review", "review")
    _item(rec["item"], st, ctx)
    if rec["category"] not in st.categories():
        raise ReviewsError(f"category {rec['category']!r} is not in the setup")
    _layer_gives(st, review, rec)


def _v_judgment(rec, st, ctx):
    review = _known(st, rec["review"], "review", "review")
    _known(st, rec["finding"], "finding", "finding")
    if rec["call"] == "merge":
        if not rec.get("into") or rec["into"] == rec["finding"]:
            raise ReviewsError("a merge names another finding in into")
        if rec["into"] not in ctx.all_ids:
            raise ReviewsError(f"into {rec['into']!r} is not a record in this folder")
        if rec.get("confidence") is not None:
            raise ReviewsError("a merge takes no confidence")
        return
    if rec.get("into") is not None:
        raise ReviewsError("into is only for a merge")
    if rec.get("confidence_kind") is None:
        raise ReviewsError("a keep or drop needs confidence_kind")
    _layer_gives(st, review, rec)


def _v_verdict(rec, st, ctx):
    if (rec.get("finding") is None) == (rec.get("item") is None):
        raise ReviewsError("a verdict names either finding or item")
    if rec.get("finding"):
        _known(st, rec["finding"], "finding", "finding")
    else:
        _item(rec["item"], st, ctx)
    if (rec["call"] != "unsure") != (rec.get("basis") is not None):
        raise ReviewsError("basis is required on defect and fine, and left out on unsure")
    for name in ("revises", "repeat_of"):
        if rec.get(name):
            _known(st, rec[name], "verdict", name)
    if rec.get("batch"):
        _known(st, rec["batch"], "batch", "batch")


def _v_defect(rec, st, ctx):
    _item(rec["item"], st, ctx)
    if rec["category"] not in st.categories():
        raise ReviewsError(f"category {rec['category']!r} is not in the setup")
    if rec.get("matches"):
        _known(st, rec["matches"], "finding", "matches")
    for r in rec.get("seen_by") or ():
        _known(st, r, "review", "seen_by")


def _v_fix(rec, st, ctx):
    target = st.by_id.get(rec["target"])
    if target is None or target["kind"] not in ("finding", "defect"):
        raise ReviewsError(f"target {rec['target']!r} is not a finding or defect in this folder")


def sample_size(rate, minimum, population) -> int:
    """max(ceil(rate * population), minimum), all of it when smaller. Decimal, so 0.1 * 30 is 3, not 4."""
    return min(population, max(math.ceil(Decimal(str(rate)) * population), minimum))


def _v_audit(rec, st, ctx):
    pop, drawn = rec["population"], rec["drawn"]
    if not pop or len(set(pop)) != len(pop) or len(set(drawn)) != len(drawn) or not set(drawn) <= set(pop):
        raise ReviewsError("an audit needs a population without repeats and a draw from it")
    if rec["of"] == "dropped":
        for fid in pop:
            _known(st, fid, "finding", "population")
    n = sample_size(rec["rate"], rec["min"], len(pop))
    if drawn != random.Random(rec["seed"]).sample(pop, n):
        raise ReviewsError(f"drawn is not the seeded draw of {n} from the population")


def _v_batch(rec, st, ctx):
    for qid, q in rec["questions"].items():
        if not (isinstance(q, dict) and (q.get("finding") is None) != (q.get("item") is None) and q.get("source") in SOURCES):
            raise ReviewsError(f"batch question {qid!r} needs finding or item, and a source")
        if q.get("finding"):
            _known(st, q["finding"], "finding", f"batch question {qid}")


def _v_retract(rec, st, ctx):
    if rec["target"] not in ctx.all_ids or "reason" not in rec or not STR[1](rec["reason"]):
        raise ReviewsError("a retract names a record in this folder and a reason")


def _v_seed(rec, st, ctx):
    if rec["seed_kind"] != "clean" and not (rec.get("category") and rec.get("location") is not None):
        raise ReviewsError("a defect or false_flag seed needs category and location")


def _v_cleared(rec, st, ctx):
    if not STR[1](rec.get("reason")):
        raise ReviewsError("cleared needs a reason")
    _known(st, rec["seed"], "seed", "seed")


def graph_problems(records) -> list[tuple[str, str]]:
    """Problems in how records point at each other: supersedes across kinds or twice, loops, bad merge targets."""
    by_id = {r["id"]: r for r in records}
    out = []
    taken = defaultdict(list)
    for r in records:
        target = r.get("supersedes")
        if target is None:
            continue
        taken[target].append(r["id"])
        if target not in by_id:
            continue
        if by_id[target]["kind"] != r["kind"]:
            out.append((r["id"], f"supersedes {target}, a {by_id[target]['kind']}, not a {r['kind']}"))
        seen, cur = {r["id"]}, target
        while cur in by_id and cur not in seen:
            seen.add(cur)
            cur = by_id[cur].get("supersedes")
        if cur in seen:
            out.append((r["id"], "supersedes loop"))
    for target, ids in taken.items():
        if len(ids) > 1:
            out.extend((i, f"also supersedes {target}; only one record may") for i in ids)
    gone = {r["supersedes"] for r in records if r.get("supersedes")} | {r["target"] for r in records if r["kind"] == "retract"}
    into, merges = {}, []
    for r in records:
        if r["kind"] == "judgment" and r["call"] == "merge" and r["id"] not in gone:
            if by_id.get(r["into"], {}).get("kind") != "finding":
                out.append((r["id"], f"merge target {r['into']} is not a finding"))
            into.setdefault(r["finding"], set()).add(r["into"])
            merges.append(r)
    for start in into:
        stack, seen = [start], set()
        while stack:
            cur = stack.pop()
            for nxt in into.get(cur, ()):
                if nxt == start:
                    out.extend((m["id"], "merge loop") for m in merges if start in (m["finding"], m["into"]))
                    stack = []
                    break
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
    return out


# --- reading and appending ---------------------------------------------------------------------------

def _parse(data: bytes, name: str):
    """Yield (line number, record, error) for each line."""
    for n, raw in enumerate(data.decode("utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            yield n, json.loads(raw), None
        except ValueError as e:
            yield n, None, f"{name} line {n}: not JSON ({e})"


def load_state(folder, name=RECORDS_FILE) -> State:
    """Read a folder's records without checking them; refuses a line that is not a record of this format."""
    path = Path(folder) / name
    if not path.is_file():
        raise ReviewsError(f"{path} not found")
    st = State()
    for n, rec, err in _parse(path.read_bytes(), name):
        if err or not isinstance(rec, dict) or rec.get("schema") != SCHEMA or not isinstance(rec.get("id"), str) or rec.get("kind") not in KINDS + SEED_KINDS:
            raise ReviewsError(err or f"{name} line {n} is not a record with schema {SCHEMA!r}; run reviews check")
        st.add(rec)
    return st


def _git_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _refuse_inside_git(folder: Path) -> None:
    probe = folder.resolve()
    while not probe.exists():
        probe = probe.parent
    if probe.is_file():
        probe = probe.parent
    env = _git_env()
    try:
        r = subprocess.run(["git", "-C", str(probe), "rev-parse", "--is-inside-git-dir"], capture_output=True, text=True, env=env, check=False)
    except OSError as e:
        raise ReviewsError(f"cannot tell whether {folder} is inside a git repository: {e}") from e
    if r.returncode == 0:
        raise ReviewsError(f"{folder} is inside a git repository; review records are private data and belong outside every repository")
    if "not a git repository" not in r.stderr:
        raise ReviewsError(f"cannot tell whether {folder} is inside a git repository: {r.stderr.strip()}")


def append(folder, record: dict, root=None) -> dict:
    """Validate one record against the folder's earlier lines and append it. Returns the record as written.

    Fills ``schema``, ``at``, ``id`` and a finding's ``key`` when absent. Two writers at once never
    interleave a line: the file is locked while the record is checked and written.
    """
    folder = Path(folder)
    _refuse_inside_git(folder)
    rec = dict(record)
    kind = rec.get("kind")
    rec.setdefault("schema", SCHEMA)
    rec.setdefault("at", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if kind in KINDS + SEED_KINDS:
        rec.setdefault("id", f"{kind}-{uuid.uuid4().hex[:12]}")
        if kind in PIPED and all(isinstance(rec.get(n), str) for n in PIPED[kind]) and not any("|" in rec[n] for n in PIPED[kind]):
            rec.setdefault("key", key_of(rec))
    folder.mkdir(parents=True, exist_ok=True)
    name = SEEDS_FILE if kind in SEED_KINDS else RECORDS_FILE
    with open(folder / name, "a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        st = State()
        for n, old, err in _parse(f.read(), name):
            if err or not isinstance(old, dict) or old.get("schema") != SCHEMA or "id" not in old:
                raise ReviewsError(err or f"{name} line {n} is not a record with schema {SCHEMA!r}; run reviews check")
            st.add(old)
        ctx = Ctx(root=str(root) if root else None, all_ids=set(st.by_id) | {rec.get("id")})
        validate(rec, st, ctx)
        bad = [m for i, m in graph_problems(st.records + [rec]) if i == rec["id"]]
        if bad:
            raise ReviewsError(f"{kind} {rec['id']}: {bad[0]}")
        f.write((json.dumps(rec, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    return rec


# --- derived facts ---------------------------------------------------------------------------------

def first_seen_waves(st: State) -> dict[str, str]:
    """Per live finding id, the first wave (in file order) that holds a finding with the same key."""
    order = {r["id"]: i for i, r in enumerate(r for r in st.records if r["kind"] == "wave")}
    first: dict[str, str] = {}
    for f in st.live("finding"):
        wave = st.by_id[f["review"]]["wave"]
        k = f.get("key") or key_of(f)
        if k not in first or order[wave] < order[first[k]]:
            first[k] = wave
    return {f["id"]: first[f.get("key") or key_of(f)] for f in st.live("finding")}


def finding_states(st: State) -> dict[str, tuple[str, str, str]]:
    """Per live finding: (own state, cluster root, root's state). States: survived, dropped, merged.

    Only the pipeline's own passes (no ``arm``) decide. The first layer in rank order whose call is not a
    keep decides: a drop ends it, a merge sends it to another finding, and the root's state is the cluster's.
    """
    rank = {n: x["rank"] for n, x in st.layers().items()}
    calls = defaultdict(list)
    for i, j in enumerate(st.live("judgment")):
        rev = st.by_id[j["review"]]
        if rev.get("arm") is None:
            calls[j["finding"]].append((rank.get(rev["layer"], 0), i, j))
    own = {}
    for f in st.live("finding"):
        own[f["id"]] = ("survived", None)
        for _, _, j in sorted(calls[f["id"]], key=lambda t: t[:2]):
            if j["call"] != "keep":
                own[f["id"]] = ("dropped", None) if j["call"] == "drop" else ("merged", j["into"])
                break
    out = {}
    for fid, (state, _) in own.items():
        cur, seen = fid, set()
        while own.get(cur, ("survived",))[0] == "merged" and cur not in seen:
            seen.add(cur)
            cur = own[cur][1]
        out[fid] = (state, cur, own.get(cur, ("survived",))[0])
    return out


def _scope_items(review, st, ctx) -> list[str]:
    if review.get("scope") is not None:
        return review["scope"]
    path = Path(_root(st, ctx)) / review["scope_file"]
    try:
        return [x.strip() for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    except OSError as e:
        raise ReviewsError(f"cannot read scope_file {review['scope_file']}: {e}") from e


def seeded_items(seeds_dir, st: State, reviews) -> set[str]:
    """Items planted as seeds in the waves these reviews belong to; empty without a seeds folder."""
    if not seeds_dir:
        return set()
    waves = {r["wave"] for r in reviews}
    return {s["item"] for s in load_state(seeds_dir, SEEDS_FILE).live("seed") if s["wave"] in waves}


def _round_reviews(st, subject, rnd, include_reconstructed):
    return [r for r in st.live("review") if r.get("arm") is None and r["subject"] == subject
            and (rnd is None or r["round"] == rnd) and (include_reconstructed or not r.get("reconstructed"))]


def population(st, of, subject, rnd, seeds_dir=None, root=None, include_reconstructed=False) -> list[dict]:
    """What an audit draws from: dropped findings the owner can judge, or items no layer raised a finding on.

    Returns finding records for ``dropped`` and ``{"item": ...}`` rows for ``unflagged``, in file order.
    """
    reviews = _round_reviews(st, subject, rnd, include_reconstructed)
    ids = {r["id"] for r in reviews}
    seeded = seeded_items(seeds_dir, st, reviews)
    findings = [f for f in st.live("finding") if f["review"] in ids]
    if of == "dropped":
        states, cats = finding_states(st), st.categories()
        return [f for f in findings if states[f["id"]][0] == "dropped" and cats[f["category"]]["judgeable"] and f["item"] not in seeded]
    ctx = Ctx(root=root)
    raised = {f["item"] for f in findings}
    items = dict.fromkeys(i for r in reviews for i in _scope_items(r, st, ctx))
    return [{"item": i} for i in items if i not in raised and i not in seeded]


def sample(folder, subject, of, rate, minimum, seed, rnd=None, strata=None, seeds_dir=None, root=None, include_reconstructed=False) -> list[dict]:
    """Draw and record the audit samples, one record per stratum. Returns the audit records written."""
    st = load_state(folder)
    pop = population(st, of, subject, rnd, seeds_dir, root, include_reconstructed)
    ids = [p["id"] if of == "dropped" else p["item"] for p in pop]
    groups: dict[str | None, list[str]] = defaultdict(list)
    for p, i in zip(pop, ids):
        if strata is None:
            groups[None].append(i)
            continue
        item = p["item"]
        if item not in strata:
            raise ReviewsError(f"item {item!r} is in no stratum of the strata file")
        groups[strata[item]].append(i)
    for a in st.live("audit"):
        if a["subject"] == subject and a.get("round") == rnd and a["of"] == of and a.get("stratum") in groups:
            raise ReviewsError(f"an audit of {of} for {subject!r} round {rnd} stratum {a.get('stratum')!r} exists; retract it to draw again")
    written = []
    for stratum, members in groups.items():
        n = sample_size(rate, minimum, len(members))
        rec = {"kind": "audit", "subject": subject, "of": of, "rate": rate, "min": minimum, "seed": seed,
               "population": members, "drawn": random.Random(seed).sample(members, n)}
        if rnd is not None:
            rec["round"] = rnd
        if stratum is not None:
            rec["stratum"] = stratum
        if include_reconstructed:
            rec["reconstructed"] = True
        written.append(append(folder, rec, root))
    return written


# --- the owner's blind page ------------------------------------------------------------------------

def _place(f) -> dict:
    return {"item": f["item"], **{n: f.get(n) for n in PLACE}}


def questions(folder, subject, rnd, seed=None, seeds_dir=None, repeat_rate=0.1, repeat_after=14, decide_first_rate=0.0,
              shown_rate=0.0, no_audit=False, now=None, root=None, include_reconstructed=False) -> tuple[str, dict]:
    """Build the page JSON and write its batch record. Returns (the JSON text, the batch record).

    A question holds an opaque id, the item and the place fields, nothing else, except in the decide-first
    and shown arms, which add the flags.
    """
    if not (0 <= decide_first_rate <= 1 and 0 <= shown_rate <= 1 and decide_first_rate + shown_rate <= 1 and 0 <= repeat_rate <= 1):
        raise ReviewsError("rates must be from 0 to 1, and --decide-first-rate plus --shown-rate at most 1")
    st = load_state(folder)
    ctx = Ctx(root=root)
    reviews = _round_reviews(st, subject, rnd, include_reconstructed)
    if not reviews:
        raise ReviewsError(f"no review of subject {subject!r} in round {rnd}")
    if seed is None:
        seed = st.by_id[reviews[0]["wave"]]["seed"]
    rng = random.Random(seed)
    seeded = seeded_items(seeds_dir, st, reviews)
    states, cats = finding_states(st), st.categories()
    in_round = {r["id"] for r in reviews}
    entries: list[tuple[dict, dict | None]] = []  # (batch entry, the finding it asks about)
    taken_findings, taken_items = set(), set()

    def add_finding(f, source, **extra):
        if f["id"] not in taken_findings and f["item"] not in seeded:
            taken_findings.add(f["id"])
            entries.append(({"finding": f["id"], "source": source, **extra}, f))

    def add_item(item, source, **extra):
        if item not in taken_items:
            taken_items.add(item)
            entries.append(({"item": item, "source": source, **extra}, None))

    for f in st.live("finding"):
        if f["review"] in in_round and states[f["id"]] == ("survived", f["id"], "survived") and cats[f["category"]]["judgeable"]:
            add_finding(f, "surfaced")
    for of, source in (("dropped", "dropped_sample"), ("unflagged", "unflagged_sample")):
        pop = population(st, of, subject, rnd, seeds_dir, root, include_reconstructed)
        key = (lambda p: p["id"]) if of == "dropped" else (lambda p: p["item"])
        audits = [a for a in st.live("audit") if a["subject"] == subject and a.get("round") == rnd and a["of"] == of]
        if pop and not no_audit and not {key(p) for p in pop} <= {x for a in audits for x in a["population"]}:
            raise ReviewsError(f"round {rnd} has {of} items an audit does not cover; run `reviews sample --of {of}` first, or give --no-audit")
        for a in audits:
            for x in a["drawn"]:
                if of == "dropped":
                    add_finding(st.by_id[x], source)
                else:
                    add_item(x, source)
    if seeds_dir:
        waves = {r["wave"] for r in reviews}
        for s in load_state(seeds_dir, SEEDS_FILE).live("seed"):
            if s["wave"] in waves:
                add_item(s["item"], "seed")
    when = now or datetime.now(UTC)
    old = []
    verdicts = st.live("verdict")
    repeated = {v.get("repeat_of") for v in verdicts}
    subject_reviews = {r["id"] for r in st.live("review") if r["subject"] == subject}
    for v in verdicts:
        if (v["flags_shown"] is False and v.get("rater", "owner") == "owner" and not v.get("repeat_of") and v["id"] not in repeated
                and datetime.fromisoformat(v["picked_at"]) <= when - timedelta(days=repeat_after)):
            f = st.by_id[v["finding"]] if v.get("finding") else None
            if (f["review"] in subject_reviews) if f else v.get("subject") == subject:
                old.append(v)
    for v in rng.sample(old, sample_size(repeat_rate, 0, len(old))) if repeat_rate else []:
        if v.get("finding"):
            add_finding(st.by_id[v["finding"]], "repeat", repeat_of=v["id"])
        else:
            add_item(v["item"], "repeat", repeat_of=v["id"])
    rng.shuffle(entries)
    eligible = [i for i, (e, f) in enumerate(entries) if f is not None and e["source"] in ("surfaced", "dropped_sample")]
    first = set(rng.sample(eligible, sample_size(decide_first_rate, 0, len(eligible))))
    rest = [i for i in eligible if i not in first]
    shown = set(rng.sample(rest, min(len(rest), sample_size(shown_rate, 0, len(eligible)))))
    page, batch_q = [], {}

    def flags(f):
        calls = sorted(((st.layers()[st.by_id[j["review"]]["layer"]]["rank"], j) for j in st.live("judgment") if j["finding"] == f["id"]), key=lambda t: t[0])
        return {"claim": f.get("claim"), "category": f["category"], "confidence": f.get("confidence"),
                "measure": {n: f.get(f"measure_{n}") for n in ("name", "value", "unit", "limit")},
                "raised_by": st.by_id[f["review"]]["layer"],
                "calls": [{"layer": st.by_id[j["review"]]["layer"], "call": j["call"], "confidence": j.get("confidence")} for _, j in calls]}

    def emit(entry, f, with_flags, **extra):
        qid = f"q{len(page) + 1:02d}"
        question = {"id": qid, **(_place(f) if f else {"item": entry["item"]})}
        if with_flags:
            question["flags"] = flags(f)
        page.append(question)
        batch_q[qid] = {**entry, **extra}
        return qid

    for i, (entry, f) in enumerate(entries):
        if i in first:
            q1 = emit(entry, f, False, mode="decide_first_blind")
            emit(entry, f, True, mode="decide_first_shown", after=q1)
        else:
            emit(entry, f, i in shown, mode="shown" if i in shown else "blind")
    bid = f"batch-{uuid.uuid4().hex[:12]}"
    text = json.dumps({"schema": QUESTIONS_SCHEMA, "batch": bid, "subject": subject, "round": rnd, "questions": page}, ensure_ascii=False, indent=2) + "\n"
    rec = append(folder, {"kind": "batch", "id": bid, "round": rnd, "subject": subject, "seed": seed, "questions": batch_q,
                          "questions_sha256": _sha256(text.encode("utf-8"))}, root)
    return text, rec


def import_verdicts(folder, choices_file, batch_id, rater="owner", root=None) -> dict[str, int]:
    """Turn the page's picks into verdict records. A question already answered from this batch gets a line
    again only when its pick changed, and then as a superseding verdict."""
    data = Path(choices_file).read_bytes()
    try:
        choices = json.loads(data)
    except ValueError as e:
        raise ReviewsError(f"{choices_file} is not JSON: {e}") from e
    st = load_state(folder)
    batch = st.by_id.get(batch_id)
    if batch is None or batch["kind"] != "batch":
        raise ReviewsError(f"batch {batch_id!r} is not a batch record in {folder}")
    if not isinstance(choices, dict) or set(choices) - set(batch["questions"]):
        raise ReviewsError(f"{choices_file} answers questions that batch {batch_id} did not ask: {sorted(set(choices) - set(batch['questions']))}")
    sha = _sha256(data)
    have = {v["choices_file"]["question"]: v for v in st.live("verdict") if v.get("batch") == batch_id and v.get("choices_file")}
    counts = {"added": 0, "unchanged": 0, "superseded": 0}
    ids: dict[str, str] = {}
    for qid, q in batch["questions"].items():
        pick = choices.get(qid)
        if pick is None:
            continue
        if not isinstance(pick, dict) or pick.get("pick") not in ("defect", "fine", "unsure"):
            raise ReviewsError(f"question {qid}: pick must be defect, fine or unsure")
        if (pick["pick"] != "unsure") != (pick.get("basis") is not None):
            raise ReviewsError(f"question {qid}: basis (objective or taste) goes with defect and fine, not unsure")
        rec = {"kind": "verdict", "call": pick["pick"], "flags_shown": q["mode"] in ("shown", "decide_first_shown"), "picked_at": pick.get("at"),
               "rater": rater, "batch": batch_id, "subject": batch["subject"], "round": batch["round"],
               "choices_file": {"file": Path(choices_file).name, "sha256": sha, "question": qid}, "note": pick.get("note", "")}
        for name in ("finding", "item", "repeat_of"):
            if q.get(name):
                rec[name] = q[name]
        if pick.get("basis"):
            rec["basis"] = pick["basis"]
        if pick.get("time_open_ms") is not None:
            rec["time_open_ms"] = pick["time_open_ms"]
        if q.get("after") in ids:
            rec["revises"] = ids[q["after"]]
        old = have.get(qid)
        if old and all(old.get(n) == rec.get(n) for n in ("call", "basis", "note", "picked_at", "time_open_ms")):
            ids[qid] = old["id"]
            counts["unchanged"] += 1
            continue
        if old:
            rec["supersedes"], rec["reason"] = old["id"], "the pick changed in a later import of the choices file"
        ids[qid] = append(folder, rec, root)["id"]
        counts["superseded" if old else "added"] += 1
    return counts


# --- check -------------------------------------------------------------------------------------------

@dataclass
class Report:
    problems: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    records: int = 0


def _git(repo, *args) -> str:
    env = _git_env()
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=False)
    except OSError as e:
        raise ReviewsError(f"cannot run git: {e}") from e
    if r.returncode != 0:
        raise ReviewsError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()}")
    return r.stdout


def unreviewed_commits(st: State, repo, branch, since, paths) -> list[tuple[str, str]]:
    """Commits on the branch since ``since`` that touch ``paths`` and that no review names, by commit or by tree."""
    spec = [f"{since}..{branch}"] if since else [branch]
    log = _git(repo, "log", "--format=%H%x09%s", *spec, "--", *[f":(glob){p}" for p in paths])
    reviewed_commits, reviewed_trees = set(), {r["tree"] for r in st.live("review") if r.get("tree")}
    for r in st.live("review"):
        if r.get("commit"):
            try:
                reviewed_commits.add(_git(repo, "rev-parse", "--verify", f"{r['commit']}^{{commit}}").strip())
            except ReviewsError:
                continue  # a commit this repository does not hold belongs to another repository
    out = []
    for line in log.splitlines():
        sha, _, subject = line.partition("\t")
        if sha not in reviewed_commits and _git(repo, "rev-parse", f"{sha}^{{tree}}").strip() not in reviewed_trees:
            out.append((sha[:10], subject))
    return out


def check(folder, root=None, repo=None, branch="HEAD", since=None, paths=()) -> Report:
    """Validate a whole folder. Raises ReviewsError only when the check cannot run."""
    folder = Path(folder)
    path = folder / RECORDS_FILE
    if not path.is_file():
        raise ReviewsError(f"{path} not found")
    if repo and not paths:
        raise ReviewsError("--repo needs --paths: the build paths a review line is expected for")
    rep = Report()
    parsed = []
    for n, rec, err in _parse(path.read_bytes(), RECORDS_FILE):
        if err:
            rep.problems.append(err)
        else:
            parsed.append((n, rec))
    ctx = Ctx(root=str(root) if root else None, strict=True, all_ids={r["id"] for _, r in parsed if isinstance(r, dict) and isinstance(r.get("id"), str)})
    st = State()
    for n, rec in parsed:
        try:
            validate(rec, st, ctx)
        except ReviewsError as e:
            rep.problems.append(f"line {n}: {e}")
        else:
            st.add(rec)
    rep.records = len(st.records)
    rep.problems += [f"{i}: {m}" for i, m in graph_problems(st.records)]
    for wave_id, name in ctx.plan_changes:
        message = f"wave {wave_id}: analysis_plan file {name} changed since the wave started"
        (rep.problems if st.setup["dataset"] == "final" else rep.notes).append(message)
    for r in st.records:
        if r["kind"] == "retract":
            rep.notes.append(f"retracted {r['target']}: {r['reason']}")
    for d in st.live("defect"):
        for r in st.live("review"):
            if (r["subject"] == d["subject"] and r.get("tree") and not d.get("seen_by") and d["category"] in r["covers"]
                    and r["tree"] not in (d.get("introduced_in"), d.get("fixed_in"))):
                try:
                    inside = d["item"] in _scope_items(r, st, ctx)
                except ReviewsError:
                    inside = False
                if inside:
                    rep.problems.append(f"{d['id']}: needs seen_by; review {r['id']} looked at an uncommitted state")
    if repo:
        rep.problems += [f"commit {sha} has no review line: {subject}" for sha, subject in unreviewed_commits(st, repo, branch, since, paths)]
    return rep

