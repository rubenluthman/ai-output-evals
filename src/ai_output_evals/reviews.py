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
import statistics
import subprocess
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from pathlib import Path

from . import __version__
from .picks import bin_index, calibration_bins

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

COMMIT_ID = ("a 40-character lowercase hex commit id", lambda v: isinstance(v, str) and re.fullmatch(r"[0-9a-f]{40}", v) is not None)

SPEC: dict[str, tuple[dict, dict]] = {
    "setup": (
        {"layers": ("a list of layers", lambda v: isinstance(v, list) and bool(v)),
         "categories": ("a list of categories", lambda v: isinstance(v, list) and bool(v)),
         "paths_relative_to": STR, "item_form": STR, "vocabulary_version": STR, "location_form": STR,
         "seeds": BOOL, "dataset": _enum("development", "pilot", "final")},
        {"item_aliases": HASHED, "records_repo": COMMIT_ID},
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
        {"category": STR, "location": TEXT, "magnitude": ("a number", _is_num), "unit": STR, "key": STR,
         "records_repo": COMMIT_ID},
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


def _refuse_wrong_repo(folder: Path, existing, rec=None) -> None:
    """Allow ``folder`` outside every git work tree, or inside one only when its records name that repository.

    ``existing`` is the records already in the folder's file; ``rec`` is the record about to be written.
    Any ``records_repo`` among them must be the same 40-character id, and that id must be a root commit
    of the work tree. No name, a second name, a work tree with no commits or another repository's id: refused.
    """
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
    if r.returncode != 0:
        if "not a git repository" not in r.stderr:
            raise ReviewsError(f"cannot tell whether {folder} is inside a git repository: {r.stderr.strip()}")
        names = {x["records_repo"] for x in [*existing, *([rec] if rec else [])] if isinstance(x, dict) and "records_repo" in x}
        if len(names) > 1:
            raise ReviewsError(f"records_repo differs between records in {folder}; one file names one repository")
        return
    if r.stdout.strip() == "true":
        raise ReviewsError(f"{folder} is inside a git repository; it is the .git folder; records never go there: move the records folder")
    names = {x.get("records_repo") for x in [*existing, *([rec] if rec else [])] if isinstance(x, dict) and "records_repo" in x}
    where = f"{folder} is inside a git repository;"
    if not names:
        raise ReviewsError(f"{where} review records belong outside every repository, or in one repository the setup names: "
                           "set records_repo to that repository's root commit in the setup, or move the folder")
    if len(names) > 1:
        raise ReviewsError(f"{where} its records name more than one records_repo ({', '.join(sorted(map(str, names)))}); "
                           "one file names one repository: use the same root commit in every record, or move the folder")
    (name,) = names
    try:
        q = subprocess.run(["git", "-C", str(probe), "rev-list", "--max-parents=0", "HEAD"], capture_output=True, text=True, env=env, check=False)
    except OSError as e:
        raise ReviewsError(f"cannot read the root commits of the repository holding {folder}: {e}") from e
    roots = q.stdout.split() if q.returncode == 0 else []
    if not roots:
        raise ReviewsError(f"{where} it has no commits, so records_repo {name} cannot match; make the first commit, or move the folder")
    if name not in roots:
        raise ReviewsError(f"{where} records_repo {name} is not one of its root commits; "
                           "name this repository's root commit in the setup, or move the folder")


def append(folder, record: dict, root=None) -> dict:
    """Validate one record against the folder's earlier lines and append it. Returns the record as written.

    Fills ``schema``, ``at``, ``id`` and a finding's ``key`` when absent. Two writers at once never
    interleave a line: the file is locked while the record is checked and written.
    """
    folder = Path(folder)
    rec = dict(record)
    kind = rec.get("kind")
    rec.setdefault("schema", SCHEMA)
    rec.setdefault("at", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if kind in KINDS + SEED_KINDS:
        rec.setdefault("id", f"{kind}-{uuid.uuid4().hex[:12]}")
        if kind in PIPED and all(isinstance(rec.get(n), str) for n in PIPED[kind]) and not any("|" in rec[n] for n in PIPED[kind]):
            rec.setdefault("key", key_of(rec))
    name = SEEDS_FILE if kind in SEED_KINDS else RECORDS_FILE
    if not (folder / name).exists():
        _refuse_wrong_repo(folder, [], rec)  # before the folder is made; a file that exists is checked under the lock
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / name, "a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        st = State()
        for n, old, err in _parse(f.read(), name):
            if err or not isinstance(old, dict) or old.get("schema") != SCHEMA or "id" not in old:
                raise ReviewsError(err or f"{name} line {n} is not a record with schema {SCHEMA!r}; run reviews check")
            st.add(old)
        _refuse_wrong_repo(folder, st.records, rec)
        ctx = Ctx(root=str(root) if root else None, all_ids=set(st.by_id) | {rec.get("id")})
        validate(rec, st, ctx)
        bad = [m for i, m in graph_problems(st.records + [rec]) if i == rec["id"]]
        if bad:
            raise ReviewsError(f"{kind} {rec['id']}: {bad[0]}")
        f.write((json.dumps(rec, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    return rec


# --- the seed guard ---------------------------------------------------------------------------------

def _run_git(repo, args, data=None, env=None) -> bytes:
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, env=env, check=False)
    except OSError as e:
        raise ReviewsError(f"cannot run git: {e}") from e
    if r.returncode != 0:
        raise ReviewsError(f"git {' '.join(args[:2])} failed: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def tree_hashes(repo, rev=None, env=None) -> dict[str, str]:
    """SHA-256 of every file git would ship, by path: the staged index, or the tree of ``rev``.

    One ``git ls-files`` or ``git ls-tree`` and one ``git cat-file --batch``, whatever the file count.
    Submodule entries have no content here and are left out. ``env`` None keeps the caller's
    environment, so a hook sees the index it is committing.
    """
    if rev is None:
        listing = _run_git(repo, ["ls-files", "-s", "-z"], env=env)
    else:
        listing = _run_git(repo, ["ls-tree", "-r", "-z", "--full-tree", rev], env=env)
    entries = []  # (path, blob id)
    for raw in listing.split(b"\0"):
        if not raw:
            continue
        head, _, path = raw.partition(b"\t")
        fields = head.decode().split()
        mode, blob = fields[0], fields[1 if rev is None else 2]
        if mode == "160000":
            continue
        entries.append((path.decode(errors="surrogateescape"), blob))
    unique = list(dict.fromkeys(b for _, b in entries))
    out = _run_git(repo, ["cat-file", "--batch"], data="".join(b + "\n" for b in unique).encode(), env=env)
    hashed, pos = {}, 0
    for blob in unique:
        end = out.index(b"\n", pos)
        header = out[pos:end].split()
        if len(header) != 3 or header[1] != b"blob":
            raise ReviewsError(f"git cat-file gave no blob for {blob}")
        size = int(header[2])
        hashed[blob] = _sha256(memoryview(out)[end + 1:end + 1 + size])
        pos = end + 1 + size + 1
    return {path: hashed[blob] for path, blob in entries}


def seed_guard(seeds_dir, repo=".", rev=None, env=None) -> list[tuple[str, str, str]]:
    """What the index (or ``rev``'s tree) holds that a live seed forbids, as (seed id, path, reason).

    Refused: any file, at any path, with a live seed's planted hash (a cleared seed's too); a seed's
    own path holding content that is neither its original nor its planted hash, unless a ``cleared``
    record names the seed; a seed's path that is absent, unless cleared. Writes nothing.
    """
    st = load_state(seeds_dir, SEEDS_FILE)
    seeds = st.live("seed")
    cleared = {c["seed"] for c in st.live("cleared")}
    held = tree_hashes(repo, rev, env)
    planted: dict[str, set[str]] = defaultdict(set)
    for s in seeds:
        for f in s["files"]:
            planted[f["after_sha256"]].add(s["id"])
    out = {(sid, path, "holds planted content") for path, digest in held.items() for sid in planted.get(digest, ())}
    for s in seeds:
        if s["id"] in cleared:
            continue
        for f in s["files"]:
            digest = held.get(f["path"])
            if digest is None:
                out.add((s["id"], f["path"], "path is absent"))
            elif digest not in (f["before_sha256"], f["after_sha256"]):
                out.add((s["id"], f["path"], "holds neither the original nor the planted content"))
    return sorted(out)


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
        # No layer names: knowing which layer spoke pulls the person toward that layer's standing, not the evidence.
        calls = sorted(((st.layers()[st.by_id[j["review"]]["layer"]]["rank"], j) for j in st.live("judgment") if j["finding"] == f["id"]), key=lambda t: t[0])
        return {"claim": f.get("claim"), "category": f["category"], "confidence": f.get("confidence"),
                "measure": {n: f.get(f"measure_{n}") for n in ("name", "value", "unit", "limit")},
                "calls": [{"call": j["call"], "confidence": j.get("confidence")} for _, j in calls]}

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



# --- the report --------------------------------------------------------------------------------------

REPORT_SCHEMA = "ai-output-evals-review-report-1"
DEFAULT_CUTOFFS = (0.5, 0.7, 0.8, 0.9, 0.95)
BOOTSTRAP_DRAWS = 10_000
Z95 = 1.96
SETTLED = ("roadmap", "hold")


def wilson(k: float, n: float) -> tuple[float, float] | None:
    """The 95 % Wilson interval of k events in n rows; None for no rows."""
    if n <= 0:
        return None
    p, z2 = k / n, Z95 * Z95
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z95 * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def clopper_pearson_upper(k: int, n: int, alpha: float = 0.05) -> float | None:
    """The exact one-sided upper bound (95 % by default) for a share seen as k events in n rows."""
    if n <= 0:
        return None
    if k >= n:
        return 1.0

    def cdf(p):
        return sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log1p(-p))
                   for i in range(k + 1))

    lo, hi = 0.0, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) > alpha else (lo, mid)
    return hi


@dataclass
class Row:
    """One row of a share: ``num`` says whether it counts as an event; ``w`` is how many rows it stands for."""
    id: str
    num: bool
    w: float
    stratum: str
    cluster: str
    c: float = 0.0  # a confidence, for the statistics that score one


def total(pairs) -> dict:
    """A number with the ``[id, weight]`` pairs it is the sum of."""
    pairs = [[i, w] for i, w in pairs]
    return {"total": math.fsum(w for _, w in pairs), "ids": pairs}


def _bootstrap(rows: list[Row]) -> tuple[float, float] | None:
    clusters: dict[str, dict[str, list[float]]] = defaultdict(dict)
    raw: dict[str, list[float]] = defaultdict(lambda: [0, 0])  # rows and events per stratum
    for r in rows:
        c = clusters[r.stratum].setdefault(r.cluster, [0.0, 0.0])
        c[0] += r.w * r.num
        c[1] += r.w
        raw[r.stratum][0] += 1
        raw[r.stratum][1] += r.num
    live, fixed_lo, fixed_hi, fixed_den = [], 0.0, 0.0, 0.0
    for stratum, groups in clusters.items():
        n, e = raw[stratum]
        den = math.fsum(c[1] for c in groups.values())
        if e == 0 or e == n:  # resampling cannot move it, so its own Wilson bounds stand, carried through its weight
            lo_p, hi_p = (0.0, wilson(0, n)[1]) if e == 0 else (wilson(n, n)[0], 1.0)
            fixed_lo, fixed_hi, fixed_den = fixed_lo + lo_p * den, fixed_hi + hi_p * den, fixed_den + den
        else:
            live.append(list(groups.values()))
    rng = random.Random(0)
    lows, highs = [], []
    for _ in range(BOOTSTRAP_DRAWS if live else 1):
        num = den = 0.0
        for groups in live:
            for c in rng.choices(groups, k=len(groups)):
                num += c[0]
                den += c[1]
        if den + fixed_den > 0:
            lows.append((num + fixed_lo) / (den + fixed_den))
            highs.append((num + fixed_hi) / (den + fixed_den))
    if not lows:
        return None
    lows.sort()
    highs.sort()
    return lows[int(0.025 * len(lows))], highs[min(len(highs) - 1, int(0.975 * len(highs)))]


def share(label: str, rows: list[Row], **extra) -> dict:
    """A share with its count, interval and method, and the ids and weights behind numerator and denominator."""
    num, den = total((r.id, r.w) for r in rows if r.num), total((r.id, r.w) for r in rows)
    fig = {"label": label, **extra, "numerator": num, "denominator": den, "rows": len(rows),
           "value": num["total"] / den["total"] if rows else None, "interval": None, "method": None}
    if not rows:
        return fig
    if all(r.w == 1 for r in rows):
        fig["interval"], fig["method"] = list(wilson(sum(r.num for r in rows), len(rows))), "Wilson"
    else:
        fig["interval"] = list(_bootstrap(rows))
        fig["method"] = (f"stratified cluster bootstrap, {BOOTSTRAP_DRAWS} draws, seed 0; a stratum with no event or only events "
                         "takes its own Wilson bound")
    return fig


# --- calibration, discrimination and agreement statistics -----------------------------------------------
# Weighted rows: ``Row.c`` is a confidence, ``Row.num`` whether the claim was right, ``Row.w`` its weight.

ECE_DRAWS = 1_000
REPEATS_NEEDED = 30  # Pombo et al. 2023 ask for 30 or more repeat judgments


def _by_confidence(rows: list[Row]) -> list[tuple[float, float, float]]:
    """(confidence, weight of right rows, weight of wrong rows) for each confidence, ascending."""
    out = []
    for c, g in groupby(sorted(rows, key=lambda r: r.c), key=lambda r: r.c):
        g = list(g)
        out.append((c, math.fsum(r.w for r in g if r.num), math.fsum(r.w for r in g if not r.num)))
    return out


def brier(rows: list[Row]) -> float | None:
    """The weighted mean of (confidence - outcome) squared."""
    den = math.fsum(r.w for r in rows)
    return math.fsum(r.w * (r.c - r.num) ** 2 for r in rows) / den if den > 0 else None


def corp(rows: list[Row]) -> list[tuple[float, float, float]]:
    """The CORP reliability curve (Dimitriadis, Gneiting and Jordan, PNAS 2021): the isotonic fit of the outcome on the
    confidence by pool-adjacent-violators, as (confidence, fitted share right, weight) for each distinct confidence."""
    blocks: list[list] = []  # [weight right, weight, [(confidence, weight)]]
    for c, right, wrong in _by_confidence(rows):
        blocks.append([right, right + wrong, [(c, right + wrong)]])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            top = blocks.pop()
            blocks[-1][0] += top[0]
            blocks[-1][1] += top[1]
            blocks[-1][2] += top[2]
    return [(c, b[0] / b[1], w) for b in blocks for c, w in b[2]]


def brier_split(rows: list[Row]) -> dict | None:
    """The Brier score as miscalibration - discrimination + uncertainty, each a difference of Brier scores against the
    pooled (CORP) fit and against the overall share right, so the three add up to the Brier score."""
    den = math.fsum(r.w for r in rows)
    if den <= 0:
        return None
    fit = {c: v for c, v, _ in corp(rows)}
    base = math.fsum(r.w * r.num for r in rows) / den

    def score(f):
        return math.fsum(r.w * (f(r) - r.num) ** 2 for r in rows) / den

    pooled = score(lambda r: fit[r.c])
    return {"miscalibration": score(lambda r: r.c) - pooled, "discrimination": score(lambda r: base) - pooled,
            "uncertainty": base * (1 - base), "brier": score(lambda r: r.c)}


def _percentile_interval(sorted_values) -> tuple:
    n = len(sorted_values)
    return sorted_values[int(0.025 * n)], sorted_values[min(n - 1, int(0.975 * n))]


def _ece_bin_count(n: int) -> int:
    return max(1, round(n ** (1 / 3)))


def ece_equal_count(rows: list[Row]) -> float | None:
    """The weighted expected calibration error on about n^(1/3) bins of equal row count (Roelofs, Cormier, Ganti and Mozer,
    "Mitigating bias in calibration error estimation", AISTATS 2022): the weight-weighted mean gap between a bin's mean
    confidence and its share right. Ten fixed bins leave a handful of rows each at a few hundred findings, so they read high."""
    n = len(rows)
    den = math.fsum(r.w for r in rows)
    if not n or den <= 0:
        return None
    ordered, k, err = sorted(rows, key=lambda r: r.c), _ece_bin_count(n), 0.0
    for i in range(k):
        part = ordered[i * n // k:(i + 1) * n // k]
        err += abs(math.fsum(r.w * r.c for r in part) - math.fsum(r.w * r.num for r in part))
    return err / den


def calibration_draws(rows: list[Row]) -> tuple[list[float], list[dict]] | None:
    """From ``ECE_DRAWS`` draws (seed 0) of outcomes from the confidences themselves, which is what perfect calibration means:
    the 95 % range of the equal-count error, and the consistency band of the CORP curve at each confidence, the bends it
    would show by chance (Dimitriadis, Gneiting and Jordan, PNAS 2021)."""
    if not rows:
        return None
    rng = random.Random(0)
    ordered = sorted(rows, key=lambda r: r.c)
    errs, fits = [], defaultdict(list)
    for _ in range(ECE_DRAWS):
        drawn = [Row(r.id, rng.random() < r.c, r.w, r.stratum, r.cluster, r.c) for r in ordered]
        errs.append(ece_equal_count(drawn))
        for c, v, _ in corp(drawn):
            fits[c].append(v)
    errs.sort()
    band = [{"confidence": c, "low": lo, "high": hi} for c, v in sorted(fits.items()) for lo, hi in [_percentile_interval(sorted(v))]]
    return list(_percentile_interval(errs)), band


def ece_range(rows: list[Row]) -> list[float] | None:
    """The 95 % range of the equal-count calibration error under perfect calibration."""
    draws = calibration_draws(rows)
    return draws[0] if draws else None


def auroc(rows: list[Row]) -> float | None:
    """The weighted area under the ROC curve: the weight of (right, wrong) pairs ordered correctly, ties counting half."""
    pos = math.fsum(r.w for r in rows if r.num)
    neg = math.fsum(r.w for r in rows if not r.num)
    if pos <= 0 or neg <= 0:
        return None
    area = below = 0.0
    for _, right, wrong in _by_confidence(rows):
        area += right * (below + wrong / 2)
        below += wrong
    return area / (pos * neg)


def average_precision(rows: list[Row]) -> float | None:
    """The area under the precision-recall curve as a step sum over distinct confidences, high to low."""
    pos = math.fsum(r.w for r in rows if r.num)
    if pos <= 0:
        return None
    tp = fp = area = 0.0
    for _, right, wrong in reversed(_by_confidence(rows)):
        tp, fp = tp + right, fp + wrong
        area += right / pos * tp / (tp + fp)
    return area


def risk_coverage(rows: list[Row], cutoffs=None) -> list[tuple[float, float, float | None]]:
    """(cutoff, coverage, risk) for accepting every row at or above each cutoff: the weight accepted over the total, and the
    weighted share of the accepted rows that are wrong. Cutoffs default to the distinct confidences, high to low."""
    den = math.fsum(r.w for r in rows)
    ordered = sorted(rows, key=lambda r: -r.c)
    cutoffs = sorted({r.c for r in rows}, reverse=True) if cutoffs is None else cutoffs
    out, k, acc, bad = [], 0, 0.0, 0.0
    for t in cutoffs:
        while k < len(ordered) and ordered[k].c >= t:
            acc, bad, k = acc + ordered[k].w, bad + ordered[k].w * (not ordered[k].num), k + 1
        out.append((t, acc / den if den else 0.0, bad / acc if acc else None))
    return out


def _draw_intervals(rows: list[Row], stat) -> list[tuple[float, float] | None]:
    """Percentile intervals of each value ``stat(rows)`` returns, from a bootstrap that resamples whole clusters within
    each stratum (``BOOTSTRAP_DRAWS`` draws, seed 0); a draw where a value is undefined leaves that draw out."""
    groups: dict[str, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        groups[r.stratum][r.cluster].append(r)
    strata = [list(g.values()) for g in groups.values()]
    rng = random.Random(0)
    cols: list[list[float]] = []
    for _ in range(BOOTSTRAP_DRAWS):
        values = stat([r for clusters in strata for c in rng.choices(clusters, k=len(clusters)) for r in c])
        cols = cols or [[] for _ in values]
        for col, v in zip(cols, values):
            if v is not None:
                col.append(v)
    out = []
    for col in cols:
        col.sort()
        out.append(_percentile_interval(col) if col else None)
    return out


def _interval(pair) -> list[float] | None:
    return list(pair) if pair else None


def calibration_statistics(rows: list[Row]) -> dict:
    """Everything the report says about one group of confidences: calibration, then discrimination."""
    point = brier(rows)
    grid = sorted({r.c for r in rows}, reverse=True)
    rc = risk_coverage(rows, grid)
    ivs = _draw_intervals(rows, lambda s: [brier(s), auroc(s), average_precision(s), *(x[2] for x in risk_coverage(s, grid))])
    method = f"stratified cluster bootstrap, {BOOTSTRAP_DRAWS} draws, seed 0, percentile interval"
    split = brier_split(rows)
    draws = calibration_draws(rows)
    return {
        "rows": total((r.id, r.w) for r in rows),
        "brier": {"value": point, "interval": _interval(ivs[0]), "method": method},
        "corp": {"curve": [{"confidence": c, "fitted": v, "weight": w} for c, v, w in corp(rows)], **split,
                 "method": "isotonic fit by pool-adjacent-violators; miscalibration - discrimination + uncertainty = Brier score",
                 "band": draws[1] if draws else None,
                 "band_method": f"2.5th to 97.5th percentile of the fit over {ECE_DRAWS} draws of outcomes from the confidences, seed 0"},
        "ece": {"value": ece_equal_count(rows), "bins": _ece_bin_count(len(rows)), "perfect_calibration_range": draws[0] if draws else None,
                "range_method": f"2.5th to 97.5th percentile of {ECE_DRAWS} draws of outcomes from the confidences, seed 0; "
                                "equal-count bins, about n^(1/3) of them"},
        "discrimination": {"auroc": {"value": auroc(rows), "interval": _interval(ivs[1]), "method": method},
                           "average_precision": {"value": average_precision(rows), "interval": _interval(ivs[2]), "method": method},
                           "risk_coverage": [{"cutoff": t, "coverage": cov, "risk": risk, "risk_interval": _interval(ivs[3 + n])}
                                             for n, (t, cov, risk) in enumerate(rc)],
                           "risk_method": "risk is the weighted share wrong among the rows at or above the cutoff; " + method},
    }


def gwet_ac1(counts) -> float | None:
    """Gwet's AC1 (Gwet, Br J Math Stat Psychol 2008) for two raters on raised or not; counts are
    (neither, only the second, only the first, both)."""
    n = sum(counts)
    if not n:
        return None
    po = (counts[0] + counts[3]) / n
    pi = ((counts[2] + counts[3]) + (counts[1] + counts[3])) / (2 * n)
    pe = 2 * pi * (1 - pi)
    return (po - pe) / (1 - pe) if pe != 1 else None


def krippendorff_alpha(counts) -> float | None:
    """Krippendorff's alpha (nominal, two raters, no missing values; Krippendorff, Content Analysis, 2004) from the same
    counts as ``gwet_ac1``; None when all the values are alike."""
    n, differ = sum(counts), counts[1] + counts[2]
    n_not, n_raised = 2 * counts[0] + differ, 2 * counts[3] + differ
    return 1 - differ * (2 * n - 1) / (n_not * n_raised) if n_not and n_raised else None


def pair_table(rows) -> dict:
    """For two layers over ``(id, weight, caught by the first, caught by the second)``: the 2 x 2 table of catches and
    misses, the double fault (both missed), and the joint misses seen over the joint misses independent layers would give,
    which is each layer's own miss weight times the other's over the total weight."""
    cells = {k: [(i, w) for i, w, a, b in rows if (a, b) == k] for k in ((True, True), (True, False), (False, True), (False, False))}
    den = math.fsum(w for _, w, _, _ in rows)
    miss_a, miss_b = math.fsum(w for _, w, a, _ in rows if not a), math.fsum(w for _, w, _, b in rows if not b)
    both = math.fsum(w for _, w in cells[(False, False)])
    expected = miss_a * miss_b / den if den else 0.0
    return {"caught_by_both": total(cells[(True, True)]), "caught_by_first_only": total(cells[(True, False)]),
            "caught_by_second_only": total(cells[(False, True)]), "missed_by_both": total(cells[(False, False)]),
            "expected_joint_misses": expected, "observed_over_expected": both / expected if expected else None}


def _ratio(num, den) -> float | None:
    return num / den if den else None


def cohen_kappa(counts) -> float | None:
    """Cohen's kappa for two raters on raised or not, from the same counts as ``gwet_ac1``."""
    n = sum(counts)
    if not n:
        return None
    pa, pb, po = (counts[2] + counts[3]) / n, (counts[1] + counts[3]) / n, (counts[0] + counts[3]) / n
    pe = (1 - pa) * (1 - pb) + pa * pb
    return (po - pe) / (1 - pe) if pe != 1 else None


def _agreement_statistics(rows) -> list[float | None]:
    """The share both raised, the two raised shares, kappa, AC1 and alpha from rows that each carry one item's six sums:
    the four cell counts, then the keys both raised and the keys either raised."""
    v = [0.0] * 6
    for r in rows:
        for i, x in enumerate(r.num):
            v[i] += x
    n = sum(v[:4])
    return [_ratio(v[4], v[5]), _ratio(v[2] + v[3], n), _ratio(v[1] + v[3], n), cohen_kappa(v[:4]), gwet_ac1(v[:4]), krippendorff_alpha(v[:4])]


def miss_by_fifth(rows: list[Row]) -> dict:
    """For the rows of one layer's drops (``num`` is whether the drop was right): in each equal-count fifth of the confidence
    range, the weighted share the owner called a defect, and whether that share falls steadily as confidence rises."""
    ordered, n = sorted(rows, key=lambda r: r.c), len(rows)
    k = min(5, n)
    fifths = []
    for i in range(k):
        part = ordered[i * n // k:(i + 1) * n // k]
        fifths.append(share("dropped findings the owner called a defect", [Row(r.id, not r.num, r.w, r.stratum, r.cluster, r.c) for r in part],
                            fifth=i + 1, confidence=[part[0].c, part[-1].c]))
    values = [f["value"] for f in fifths]
    return {"fifths": fifths, "falls_steadily": all(a is not None and b is not None and a >= b for a, b in zip(values, values[1:])) if k > 1 else None}


def choose_cutoff(steps, target: float) -> float | None:
    """Fixed-sequence testing (Angelopoulos, Bates, Fisch, Lei and Schuster, "Learn then test", Annals of Applied Statistics
    2025): the ``(cutoff, upper bound)`` steps are tried from the strictest cutoff down, and the answer is the last cutoff
    before the first whose bound is above ``target``; None when the strictest one already fails. A cutoff that accepts
    nothing has no bound and is skipped."""
    chosen = None
    for cutoff, bound in sorted(((c, b) for c, b in steps if b is not None), reverse=True):
        if bound > target:
            break
        chosen = cutoff
    return chosen


def _stratum(a: dict) -> str:
    return f"{a['subject']}/round {a.get('round')}/{a.get('stratum', 'all')}"


class _Report:
    """Everything the report reads, worked out once."""

    def __init__(self, st, seeds_dir, repo, subject, include_reconstructed, root):
        self.st, self.repo, self.ctx = st, repo, Ctx(root=root)
        self.ancestry: dict = {}
        self.scopes: dict[str, frozenset[str]] = {}
        self.subject_ok = lambda r: (subject is None or r.get("subject") == subject) and (include_reconstructed or not r.get("reconstructed"))
        self.reviews = [r for r in st.live("review") if self.subject_ok(r)]
        self.pipe = [r for r in self.reviews if r.get("arm") is None]
        self.pipe_ids = {r["id"] for r in self.pipe}
        self.seeds = load_state(seeds_dir, SEEDS_FILE).live("seed") if seeds_dir else []
        waves = {r["wave"] for r in self.reviews}
        self.seeded = {s["item"] for s in self.seeds if s["wave"] in waves}
        self.audits = [a for a in st.live("audit") if self.subject_ok(a)]
        self.states = finding_states(st)
        self.cats = st.categories()
        self.rank = {n: x["rank"] for n, x in st.layers().items()}
        self.layers = sorted(self.rank, key=self.rank.get)
        review_ids = {r["id"] for r in self.reviews}
        self.findings = {f["id"]: f for f in st.live("finding") if f["review"] in review_ids}
        self.layer_of = {r["id"]: r["layer"] for r in self.reviews}
        self.weights()
        self.verdicts()
        self.info = {fid: self.classify(f) for fid, f in self.findings.items()}

    def weights(self):
        self.drawn: dict[str, tuple[float, str]] = {}
        self.dropped_population: set[str] = set()
        for a in self.audits:
            if a["of"] == "dropped":
                self.dropped_population |= set(a["population"])
                for fid in a["drawn"]:
                    self.drawn[fid] = (len(a["population"]) / len(a["drawn"]), _stratum(a))

    def weight_of(self, root: str) -> tuple[float | None, str]:
        if self.states[root][0] == "survived":
            return 1.0, "survived"
        if root in self.drawn:
            return self.drawn[root]
        return (0.0, "undrawn") if root in self.dropped_population else (None, "unaudited")

    def verdicts(self):
        self.main: dict[str, dict] = {}
        self.taste: dict[str, dict] = {}
        self.shown: list[dict] = []
        self.settled: dict[str, str] = {}
        self.item_verdicts: dict[str, dict] = {}
        for v in self.st.live("verdict"):
            if v.get("rater", "owner") != "owner" or v.get("repeat_of"):
                continue
            root = self.states[v["finding"]][1] if v.get("finding") in self.states else None
            if v["flags_shown"] or v.get("revises"):
                self.shown.append(v)
                continue
            if root is None:
                if v.get("item"):
                    self.item_verdicts.setdefault(v["item"], v)
                continue
            (self.taste if v.get("basis") == "taste" else self.main).setdefault(root, v)
            if v.get("action") in SETTLED:
                self.settled[root] = min(v["at"], self.settled.get(root, v["at"]))

    def classify(self, f) -> dict:
        root = self.states[f["id"]][1]
        w, stratum = self.weight_of(root)
        v = self.main.get(root)
        if not self.cats[f["category"]]["judgeable"]:
            status = "non_judgeable"
        elif w is None:
            status = "unaudited"
        elif w == 0:
            status = "undrawn"
        elif v:
            status = v["call"]
        elif root in self.taste:
            status = "taste"
        else:
            status = "pending"
        return {"root": root, "w": w or 0.0, "stratum": stratum, "status": status, "verdict": v, "layer": self.layer_of[f["review"]],
                "pipe": f["review"] in self.pipe_ids and f["item"] not in self.seeded}

    def row(self, fid, num, stratum=None, c=0.0) -> Row:
        i = self.info[fid]
        return Row(fid, num, i["w"], stratum or i["stratum"], i["root"], c)

    # --- git ancestry and the presence rule ---

    def ancestor(self, a, b) -> bool:
        if a == b:
            return True
        if not self.repo:
            return False
        if (a, b) not in self.ancestry:
            try:
                r = subprocess.run(["git", "-C", str(self.repo), "merge-base", "--is-ancestor", a, b], capture_output=True, text=True,
                                   env=_git_env(), check=False)
            except OSError as e:
                raise ReviewsError(f"cannot run git: {e}") from e
            self.ancestry[(a, b)] = r.returncode == 0
        return self.ancestry[(a, b)]

    def scope(self, rv) -> frozenset[str]:
        if rv["id"] not in self.scopes:
            self.scopes[rv["id"]] = frozenset(_scope_items(rv, self.st, self.ctx))
        return self.scopes[rv["id"]]

    def present(self, rv, u) -> bool:
        if rv["id"] in u["sightings"] or rv["id"] in u["seen_by"]:
            return True
        if rv.get("tree") is not None:  # an uncommitted state matches by its own tree only, never through base_commit
            return u["intro"] is not None and rv["tree"] == u["intro"] and rv["tree"] != u["fixed"]
        c = rv["commit"]
        if u["fixed"] and self.ancestor(u["fixed"], c):
            return False
        if u["intro"]:
            return self.ancestor(u["intro"], c)
        return any(self.ancestor(sc, c) for sc in u["sight_commits"])

    def looked(self, rv, u) -> bool:
        """Did this pass look at the unit's item, cover its category and master, and review a state that had it?"""
        if u["item"] not in self.scope(rv) or u["category"] not in rv["covers"]:
            return False
        if rv.get("masters") is not None and u["master"] and u["master"] not in rv["masters"]:
            return False
        if u["settled"] and rv["id"] not in u["sightings"] and rv["at"] > u["settled"]:
            return False  # settled for later: charged once, to the passes before
        return self.present(rv, u)


def _units(R: _Report) -> tuple[list[dict], list[dict], list[dict]]:
    """(known defect units, defects found by the unflagged audit, defect records that match an undrawn drop)."""
    st = R.st
    fixes = defaultdict(dict)
    for fx in st.live("fix"):
        fixes[fx["target"]] = fx
    clusters = defaultdict(list)
    for fid, i in R.info.items():
        clusters[i["root"]].append(fid)
    known = []
    for root, fids in clusters.items():
        i = R.info[root] if root in R.info else None
        if i is None or not i["pipe"] or i["status"] != "defect":
            continue
        f = R.findings[root]
        members = [m for m in fids if R.info[m]["pipe"]]
        revs = {R.findings[m]["review"] for m in members} & R.pipe_ids
        fx = next((fixes[t] for t in [root, *fids] if t in fixes), {})
        known.append({"id": root, "kind": "cluster", "item": f["item"], "category": f["category"], "master": f.get("master") or "",
                      "w": i["w"], "stratum": i["stratum"], "raisers": {R.layer_of[r] for r in revs}, "sightings": revs, "seen_by": set(),
                      "sight_commits": [st.by_id[r]["commit"] for r in revs if st.by_id[r].get("commit")],
                      "intro": fx.get("introduced_in"), "fixed": fx.get("fixed_in"), "settled": R.settled.get(root)})
    audit_found, undrawn = [], []
    unflagged = [a for a in R.audits if a["of"] == "unflagged"]
    for d in st.live("defect"):
        if not R.subject_ok(d):
            continue
        fx = fixes.get(d["id"], {})
        u = {"id": d["id"], "kind": "defect", "item": d["item"], "category": d["category"], "master": d.get("master") or "", "w": 1.0,
             "stratum": "defect records", "raisers": set(), "sightings": set(), "seen_by": set(d.get("seen_by") or ()), "sight_commits": [],
             "intro": fx.get("introduced_in", d.get("introduced_in")), "fixed": fx.get("fixed_in", d.get("fixed_in")), "settled": None}
        if d.get("matches"):
            m = d["matches"]
            if m in R.info and R.info[m]["status"] == "undrawn":
                undrawn.append(u)  # the audit weights already stand for it, so it stays out of the weighted figures
            continue
        a = next((a for a in unflagged if d["item"] in a["drawn"]), None)
        if a:
            u["w"], u["stratum"] = len(a["population"]) / len(a["drawn"]), _stratum(a)
            audit_found.append(u)
        else:
            known.append(u)
    return known, audit_found, undrawn


def _passes(R: _Report, u) -> list[dict]:
    return [rv for rv in R.pipe if R.looked(rv, u)]


def _layer_figures(R: _Report, known, audit_found) -> dict:
    out = {}
    judgments = defaultdict(dict)  # layer -> finding -> first live call
    for j in R.st.live("judgment"):
        rv = R.st.by_id[j["review"]]
        if rv["id"] in R.pipe_ids and j["finding"] in R.info:
            judgments[rv["layer"]].setdefault(j["finding"], j)
    raised_by = defaultdict(set)  # defect cluster root -> the layers that raised any finding in it
    for i in R.info.values():
        if i["pipe"]:
            raised_by[i["root"]].add(i["layer"])
    for layer in R.layers:
        mine = [(fid, i) for fid, i in R.info.items() if i["pipe"] and i["layer"] == layer]
        lay = {"layer": layer, "rank": R.rank[layer]}
        lay["raised"] = total((fid, 1) for fid, _ in mine)
        lay["by_category"] = {c: total((fid, 1) for fid, i in mine if R.findings[fid]["category"] == c) for c in R.cats}
        lay["non_judgeable"] = sorted(c for c, x in R.cats.items() if not x["judgeable"])
        lay["precision"] = share("precision of raised findings", [R.row(fid, i["status"] == "defect") for fid, i in mine if i["status"] in ("defect", "fine")])
        for status in ("unsure", "pending", "taste"):
            lay[status] = total((fid, i["w"]) for fid, i in mine if i["status"] == status)
        for status in ("undrawn", "unaudited"):
            lay[status] = total((fid, 1) for fid, i in mine if i["status"] == status)
        calls = judgments.get(layer, {})
        if calls:
            def rows(call, right):
                return [R.row(fid, R.info[fid]["status"] == right) for fid, j in calls.items()
                        if j["call"] == call and R.info[fid]["pipe"] and R.info[fid]["status"] in ("defect", "fine")]
            lay["keep_precision"] = share("kept findings the owner called a defect", rows("keep", "defect"))
            lay["drop_precision"] = share("dropped findings the owner called fine", rows("drop", "fine"))
            reach = [Row(root, calls[root]["call"] == "keep", R.info[root]["w"], R.info[root]["stratum"], root)
                     for root, i in R.info.items() if root == i["root"] and i["pipe"] and i["status"] == "defect" and root in calls]
            lay["share_kept"] = share("defect units reaching the layer that it kept", reach)
        lay["recall"] = _recall(R, layer, known)
        lay["estimated_recall"] = _estimated(layer, known, audit_found)
        lay["statistics"] = {"only_this_layer_caught": total((u["id"], u["w"]) for u in known if u["raisers"] == {layer}),
                             "added_false_flags": total((fid, i["w"]) for fid, i in mine if i["status"] == "fine" and raised_by[i["root"]] == {layer}),
                             "note": "known defect units no other layer raised; this layer's findings the owner called fine that no other layer raised"}
        out[layer] = lay
    return out


def _unit_row(u, num) -> Row:
    return Row(u["id"], num, u["w"], u["stratum"], u["id"])


def _recall(R: _Report, layer, known) -> dict:
    mine = [rv for rv in R.pipe if rv["layer"] == layer]
    rows = [_unit_row(u, layer in u["raisers"]) for u in known if layer in u["raisers"] or any(R.looked(rv, u) for rv in mine)]
    fig = share("known-defect recall", rows)
    fig["bound"] = "an upper bound: defects no layer raised and nobody has found count nowhere"
    return fig


def _estimated(layer, known, audit_found) -> dict:
    rows = [_unit_row(u, layer in u["raisers"]) for u in known] + [_unit_row(u, False) for u in audit_found]
    return share("estimated recall", rows)


def _escapes(R: _Report, known, audit_found, undrawn) -> list[dict]:
    out = []
    for kind, units in (("raised by no layer", [u for u in known if u["kind"] == "defect"]), ("found by the unflagged audit", audit_found),
                        ("raised, then dropped and not drawn", undrawn)):
        for u in units:
            passes = _passes(R, u)
            out.append({"id": u["id"], "kind": kind, "weight": u["w"], "passes": [rv["id"] for rv in passes],
                        "layers": sorted({rv["layer"] for rv in passes}), "counted_in_weighted_figures": kind != "raised, then dropped and not drawn"})
    return out


def _unit_pairs(R: _Report, known, a, b) -> list[tuple]:
    """(unit id, weight, caught by a, caught by b) for the known defect units both layers had a pass that looked at."""
    def looked(layer, u):
        return layer in u["raisers"] or any(R.looked(rv, u) for rv in R.pipe if rv["layer"] == layer)
    return [(u["id"], u["w"], a in u["raisers"], b in u["raisers"]) for u in known if looked(a, u) and looked(b, u)]


def _seed_outcomes(R: _Report) -> dict[str, dict]:
    """For each seed: the layers whose pass looked at it, the layers that raised a finding with its key, and the layers that
    raised any finding on its item."""
    by_key, by_item = defaultdict(set), defaultdict(set)
    for f in R.findings.values():
        if f["review"] in R.pipe_ids:
            by_key[f.get("key") or key_of(f)].add(R.layer_of[f["review"]])
            by_item[f["item"]].add(R.layer_of[f["review"]])
    waves = {r["wave"] for r in R.reviews}
    return {s["id"]: {"seed": s, "looked": {rv["layer"] for rv in R.pipe if rv["wave"] == s["wave"] and s["item"] in R.scope(rv)
                                            and (s["seed_kind"] != "defect" or s["category"] in rv["covers"])},
                      "caught": by_key.get(s.get("key") or key_of(s), set()), "on_item": by_item.get(s["item"], set())}
            for s in R.seeds if s["wave"] in waves}


def _seed_pairs(outcomes, a, b) -> list[tuple]:
    return [(i, 1.0, a in o["caught"], b in o["caught"]) for i, o in outcomes.items()
            if o["seed"]["seed_kind"] == "defect" and a in o["looked"] and b in o["looked"]]


def _agreement(R: _Report, known) -> list[dict]:
    """Per pair of layers that raised findings: over the cells (item, category) both covered in the same round, the share of
    raised keys both raised and Cohen's kappa, Gwet's AC1 and Krippendorff's alpha on raised or not. A cell only one layer
    covered is left out. Beside them, over the known defect units and over the caught seeds, the 2 x 2 table of catches."""
    raisers = [layer for layer in R.layers if any(i["layer"] == layer and i["pipe"] for i in R.info.values())]
    rounds = sorted({(r["subject"], r["round"]) for r in R.pipe})

    def side(layer, rnd):
        revs = [r for r in R.pipe if r["layer"] == layer and (r["subject"], r["round"]) == rnd]
        items, covers = set(), set()
        for r in revs:
            items |= set(R.scope(r))
            covers |= set(r["covers"])
        keys = {}
        for fid, i in R.info.items():
            f, rv = R.findings[fid], R.st.by_id[R.findings[fid]["review"]]
            if i["pipe"] and i["layer"] == layer and (rv["subject"], rv["round"]) == rnd:
                keys[(f["item"], f["category"], f["location"])] = fid
        return items, covers, keys

    outcomes = _seed_outcomes(R)
    out = []
    for n_a, a in enumerate(raisers):
        for b in raisers[n_a + 1:]:
            both, either = [], []
            per_item: dict[str, list[float]] = defaultdict(lambda: [0.0] * 6)  # by item, the bootstrap's clusters: 4 cells by (a raised) * 2 + (b raised), keys both raised, keys either raised
            for rnd in rounds:
                ia, ca, ka = side(a, rnd)
                ib, cb, kb = side(b, rnd)
                items, covers = ia & ib, ca & cb
                ka = {k: v for k, v in ka.items() if k[0] in items and k[1] in covers}
                kb = {k: v for k, v in kb.items() if k[0] in items and k[1] in covers}
                for k in ka.keys() | kb.keys():
                    (both if k in ka and k in kb else either).append(f"{rnd[0]}/{rnd[1]}/{'|'.join(k)}")
                    per_item[k[0]][4 if k in ka and k in kb else 5] += 1
                cells_a, cells_b = {k[:2] for k in ka}, {k[:2] for k in kb}
                for item in items:
                    for cat in covers:
                        per_item[item][((item, cat) in cells_a) * 2 + ((item, cat) in cells_b)] += 1
            names = ("share_both_raised", "raised_share_first", "raised_share_second", "kappa", "ac1", "krippendorff_alpha")
            rows = [Row(item, v, 1.0, "cells", item) for item, v in per_item.items()]
            point = dict(zip(names, _agreement_statistics(rows)))
            ivs = _draw_intervals(rows, _agreement_statistics) if rows else [None] * 6
            out.append({"layers": [a, b], "shared": total((k, 1) for k in both), "raised_by_either": total((k, 1) for k in both + either),
                        "share_both_raised": point["share_both_raised"], "cells": round(sum(sum(v[:4]) for v in per_item.values())),
                        "raised_share": [point["raised_share_first"] or 0, point["raised_share_second"] or 0],
                        "kappa": point["kappa"],
                        "statistics": {"ac1": point["ac1"], "krippendorff_alpha": point["krippendorff_alpha"],
                                       "intervals": {name: _interval(iv) for name, iv in zip(names, ivs)},
                                       "intervals_method": f"bootstrap over items, {BOOTSTRAP_DRAWS} draws, seed 0, percentile interval",
                                       "known_units": pair_table(_unit_pairs(R, known, a, b)),
                                       "seeds": pair_table(_seed_pairs(outcomes, a, b))}})
    return out


def _calibration(R: _Report) -> list[dict]:
    groups: dict[tuple, list] = defaultdict(list)
    for fid, i in R.info.items():
        f = R.findings[fid]
        if i["pipe"] and i["status"] in ("defect", "fine") and f.get("confidence") is not None:
            groups[(i["layer"], f["confidence_kind"], "findings")].append(R.row(fid, i["status"] == "defect", c=f["confidence"]))
    for j in R.st.live("judgment"):
        i = R.info.get(j["finding"])
        rv = R.st.by_id[j["review"]]
        if i and i["pipe"] and rv["id"] in R.pipe_ids and j["call"] in ("keep", "drop") and j.get("confidence") is not None and i["status"] in ("defect", "fine"):
            right = i["status"] == ("defect" if j["call"] == "keep" else "fine")
            groups[(rv["layer"], j["confidence_kind"], j["call"])].append(R.row(j["finding"], right, c=j["confidence"]))
    out = []
    for (layer, kind, what), rows in sorted(groups.items()):
        bins, err = calibration_bins([(r.c, r.num, r.w) for r in rows])
        stats = calibration_statistics(rows)
        if what == "drop":
            stats["miss_by_fifth"] = miss_by_fifth(rows)
        out.append({"layer": layer, "confidence_kind": kind, "of": what, "error": err, "statistics": stats,
                    "bins": [{"low": b.low, "weight": total((r.id, r.w) for r in rows if bin_index(r.c) == round(b.low * 10)),
                              "confidence": b.confidence, "share": b.share} for b in bins]})
    return out


def _work_saved(R: _Report, cutoffs, alpha=0.05) -> list[dict]:
    groups: dict[tuple, list] = defaultdict(list)
    for fid, i in R.info.items():
        f = R.findings[fid]
        if i["pipe"] and i["status"] in ("defect", "fine") and f.get("confidence") is not None:
            groups[(i["layer"], f["confidence_kind"])].append((fid, f["confidence"], i))
    out = []
    for (layer, kind), rows in sorted(groups.items()):
        for c in cutoffs:
            above = [(fid, i) for fid, conf, i in rows if conf >= c]
            fine = [(fid, i) for fid, i in above if i["status"] == "fine"]
            k, n = len(fine), len(above)
            seen, ms = set(), []
            for _, i in above:
                v = i["verdict"]
                if v["id"] not in seen and v.get("time_open_ms") is not None:
                    seen.add(v["id"])
                    ms.append((v["id"], v["time_open_ms"]))
            out.append({"layer": layer, "confidence_kind": kind, "cutoff": c,
                        "accepted": total((fid, i["w"]) for fid, i in above), "of_them_fine": total((fid, i["w"]) for fid, i in fine),
                        "miss_rate": _ratio(math.fsum(i["w"] for _, i in fine), math.fsum(i["w"] for _, i in above)),
                        "miss_rate_rows": [k, n], "miss_rate_upper_bound": clopper_pearson_upper(k, n, alpha),
                        "bound_method": f"Clopper-Pearson, one-sided {100 * (1 - alpha):g} %, on unweighted rows",
                        "time_open_ms": total(ms),
                        "defects_below_cutoff": total((fid, i["w"]) for fid, conf, i in rows if conf < c and i["status"] == "defect")})
    return out


def _seed_figures(R: _Report, pipe_reviews, seeds) -> list[dict]:
    pipe_ids = {r["id"] for r in pipe_reviews}
    """Seed recall per layer, category and size class, never pooled; clean-control and false-flag rates; the owner's recall."""
    by_key = defaultdict(list)
    for fid, f in R.findings.items():
        if f["review"] in pipe_ids:
            by_key[f.get("key") or key_of(f)].append(f)
    out = []
    groups = defaultdict(list)
    for s in seeds:
        if s["seed_kind"] == "defect":
            groups[(s["category"], s["size_class"])].append(s)
    for layer in sorted({r["layer"] for r in pipe_reviews}, key=R.rank.get):
        mine = [r for r in pipe_reviews if r["layer"] == layer]
        for (cat, size), group in sorted(groups.items()):
            rows = []
            for s in group:
                if any(r["wave"] == s["wave"] and s["item"] in R.scope(r) and cat in r["covers"] for r in mine):
                    caught = any(R.layer_of[f["review"]] == layer for f in by_key.get(s.get("key") or key_of(s), ()))
                    rows.append(Row(s["id"], caught, 1, "seeds", s["id"]))
            out.append(share("seed recall", rows, kind="recall", layer=layer, category=cat, size_class=size))
        mine_ids = {r["id"] for r in mine}
        clean = [Row(s["id"], any(f["review"] in mine_ids and f["item"] == s["item"] for f in R.findings.values()), 1, "seeds", s["id"])
                 for s in seeds if s["seed_kind"] == "clean" and any(r["wave"] == s["wave"] and s["item"] in R.scope(r) for r in mine)]
        out.append(share("false-flag rate on clean controls", clean, kind="clean", layer=layer))
        called = {}
        for j in R.st.live("judgment"):
            if R.st.by_id[j["review"]]["layer"] == layer and j["review"] in pipe_ids and j["call"] in ("keep", "drop"):
                called.setdefault(j["finding"], j["call"])
        flags = [Row(s["id"], called[f["id"]] == "drop", 1, "seeds", s["id"]) for s in seeds if s["seed_kind"] == "false_flag"
                 for f in by_key.get(s.get("key") or key_of(s), ()) if f["id"] in called]
        if flags:
            out.append(share("planted false flags dropped", flags, kind="false_flags", layer=layer))
    for (cat, size), group in sorted(groups.items()):
        rows = [Row(s["id"], R.item_verdicts[s["item"]]["call"] == "defect", 1, "seeds", s["id"]) for s in group
                if s["item"] in R.item_verdicts and R.item_verdicts[s["item"]]["call"] in ("defect", "fine")]
        out.append(share("owner's recall on seeds", rows, kind="owner", category=cat, size_class=size))
    return out


def _cutoff_choice(work_saved, target, alpha) -> list[dict]:
    steps = defaultdict(list)
    for w in work_saved:
        steps[(w["layer"], w["confidence_kind"])].append((w["cutoff"], w["miss_rate_upper_bound"]))
    return [{"layer": layer, "confidence_kind": kind, "miss_target": target, "alpha": alpha, "cutoff": choose_cutoff(st, target),
             "tested": [{"cutoff": c, "upper_bound": b, "passed": b <= target} for c, b in sorted(st, reverse=True) if b is not None],
             "method": "fixed-sequence testing from the strictest cutoff down; the last cutoff before the first whose exact one-sided "
                       f"{100 * (1 - alpha):g} % upper bound on the miss rate is above the target"}
            for (layer, kind), st in sorted(steps.items())]


def _owner_agreement(R: _Report) -> dict:
    """The owner's own agreement on repeat questions with their earlier call (defect or fine only), with the repeat count."""
    pairs = []
    for v in R.st.live("verdict"):
        first = R.st.by_id.get(v.get("repeat_of"))
        if first and v.get("rater", "owner") == "owner" and R.subject_ok(v) and {first["call"], v["call"]} <= {"defect", "fine"}:
            pairs.append((v, first))

    def figures(group):
        counts = [0, 0, 0, 0]
        for v, first in group:
            counts[(first["call"] == "defect") * 2 + (v["call"] == "defect")] += 1
        n = len(group)
        return {"repeats": total((v["id"], 1) for v, _ in group),
                "agreement": share("owner repeated the earlier call", [Row(v["id"], v["call"] == first["call"], 1, "repeats", v["id"]) for v, first in group]),
                "kappa": cohen_kappa(counts), "ac1": gwet_ac1(counts),
                "note": None if n >= REPEATS_NEEDED else f"{n} repeats; 30 or more are needed (Pombo et al. 2023), so read no ceiling from these"}
    return {"all": figures(pairs), "by_basis": {b: figures([(v, f) for v, f in pairs if f.get("basis") == b]) for b in ("objective", "taste")}}


def _arms(R: _Report) -> list[dict]:
    pipe_by_key = defaultdict(list)
    for fid, i in R.info.items():
        if i["pipe"]:
            f = R.findings[fid]
            pipe_by_key[(R.st.by_id[f["review"]]["subject"], R.st.by_id[f["review"]]["round"], f.get("key") or key_of(f))].append(fid)
    out = []
    names = sorted({r["arm"] for r in R.reviews if r.get("arm") is not None})
    for arm in names:
        revs = [r for r in R.reviews if r.get("arm") == arm]
        ids = {r["id"] for r in revs}
        rows, unmatched = [], []
        for fid, f in R.findings.items():
            if f["review"] not in ids or f["item"] in R.seeded:
                continue
            rv = R.st.by_id[f["review"]]
            match = next((p for p in pipe_by_key.get((rv["subject"], rv["round"], f.get("key") or key_of(f)), ()) if R.info[p]["status"] in ("defect", "fine")), None)
            if match:
                rows.append(Row(fid, R.info[match]["status"] == "defect", R.info[match]["w"], R.info[match]["stratum"], R.info[match]["root"]))
            else:
                unmatched.append(fid)
        entry = {"arm": arm, "layers": sorted({r["layer"] for r in revs}), "raised": total((fid, 1) for fid, f in R.findings.items() if f["review"] in ids),
                 "precision": share("precision against the round's blind verdicts, matched by key", rows), "unmatched": total((u, 1) for u in unmatched)}
        kept, dropped = [], []
        for j in R.st.live("judgment"):
            if j["review"] in ids and j["finding"] in R.info and R.info[j["finding"]]["status"] in ("defect", "fine"):
                i = R.info[j["finding"]]
                if j["call"] == "keep":
                    kept.append(R.row(j["finding"], i["status"] == "defect"))
                elif j["call"] == "drop":
                    dropped.append(R.row(j["finding"], i["status"] == "fine"))
        if kept or dropped:
            entry["keep_precision"], entry["drop_precision"] = share("defects among kept findings", kept), share("false findings among dropped", dropped)
        entry["seeds"] = _seed_figures(R, revs, R.seeds) if R.seeds else []
        out.append(entry)
    return out


def _flags(R: _Report) -> dict:
    first = {v["id"]: v for v in R.st.live("verdict")}
    revised = [v for v in R.shown if v.get("revises") in first]
    changed = [(v["id"], 1) for v in revised if v["call"] != first[v["revises"]]["call"]]
    to_defect = [(v["id"], 1) for v in revised if v["call"] == "defect" and first[v["revises"]]["call"] != "defect"]
    to_fine = [(v["id"], 1) for v in revised if v["call"] == "fine" and first[v["revises"]]["call"] != "fine"]
    modes = {}
    for v in R.st.live("verdict"):
        b = R.st.by_id.get(v.get("batch"))
        q = (v.get("choices_file") or {}).get("question")
        if b and q in b["questions"] and v.get("time_open_ms") is not None:
            modes.setdefault(b["questions"][q]["mode"], []).append(v["time_open_ms"])
    seeds = {k: [] for k in ("layers right", "layers wrong", "no layer covered it")}
    for o in _seed_outcomes(R).values():
        s = o["seed"]
        v = R.item_verdicts.get(s["item"])
        if not v or v["call"] not in ("defect", "fine"):
            continue
        kind = s["seed_kind"]
        if not o["looked"]:
            state = "no layer covered it"
        elif kind == "defect":
            state = "layers right" if o["caught"] else "layers wrong"
        else:  # a clean control or a planted false flag: the layers are right to leave it alone
            state = "layers wrong" if (o["on_item"] if kind == "clean" else o["caught"]) else "layers right"
        seeds[state].append(Row(s["id"], v["call"] == ("defect" if kind == "defect" else "fine"), 1, "seeds", s["id"]))
    return {"flags_shown_verdicts": total((v["id"], 1) for v in R.shown), "revising": total((v["id"], 1) for v in revised),
            "changed": total(changed), "changed_to_defect": total(to_defect), "changed_to_fine": total(to_fine),
            "owner_accuracy_on_seeds_by_layers": [share("owner's call on seeds was right", rows, layers=k) for k, rows in seeds.items()],
            "median_time_open_ms_by_question_form": {m: statistics.median(t) for m, t in sorted(modes.items())}}


def _taste(R: _Report) -> dict:
    return {c: total((fid, i["w"]) for fid, i in R.info.items() if i["pipe"] and i["status"] == "taste" and R.findings[fid]["category"] == c)
            for c in R.cats}


def _sha_file(path) -> str | None:
    p = Path(path)
    return _sha256(p.read_bytes()) if p.is_file() else None


def report(folder, repo=None, subject=None, include_reconstructed=False, seeds_dir=None, root=None, cutoffs=DEFAULT_CUTOFFS,
           miss_target=None, alpha=0.05) -> dict:
    """The report as a dictionary: every figure with its count, interval, method and the ids and weights behind it."""
    if not 0 < alpha < 1 or (miss_target is not None and not 0 < miss_target < 1):
        raise ReviewsError("--alpha and --miss-target must lie between 0 and 1")
    st = load_state(folder)
    if st.setup is None:
        raise ReviewsError("the folder has no setup record")
    if st.setup.get("seeds") and not seeds_dir:
        raise ReviewsError("the setup says seeds: true, so seeded findings sit among the real ones; give --seeds DIR")
    R = _Report(st, seeds_dir, repo, subject, include_reconstructed, root)
    known, audit_found, undrawn = _units(R)
    kinds = Counter(r["kind"] for r in st.records)
    work_saved = _work_saved(R, cutoffs, alpha)
    rep = {"schema": REPORT_SCHEMA,
           "header": {"package_version": __version__, "records_sha256": _sha_file(Path(folder) / RECORDS_FILE),
                      "seeds_sha256": _sha_file(Path(seeds_dir) / SEEDS_FILE) if seeds_dir else None, "records": dict(kinds),
                      "dataset": st.setup["dataset"], "subject": subject, "reconstructed_included": include_reconstructed,
                      "ancestry": "git" if repo else "equal commits only (no --repo)"},
           "layers": _layer_figures(R, known, audit_found), "escapes": _escapes(R, known, audit_found, undrawn),
           "agreement": _agreement(R, known), "calibration": _calibration(R), "work_saved": work_saved,
           "cutoff_choice": _cutoff_choice(work_saved, miss_target, alpha) if miss_target is not None else [],
           "owner_agreement": _owner_agreement(R),
           "taste": _taste(R), "arms": _arms(R), "flags_shown": _flags(R),
           "seeds": _seed_figures(R, R.pipe, R.seeds) if R.seeds else [],
           "statistics": {}}  # reserved for the later statistics
    return rep


def _fmt(x) -> str:
    return "-" if x is None else f"{x:.3g}"


def _ivfmt(iv) -> str:
    return "(no interval)" if iv is None else f"[{_fmt(iv[0])}, {_fmt(iv[1])}]"


def _pairs(t: dict) -> str:
    return ", ".join(f"{i}:{_fmt(w)}" for i, w in t["ids"]) or "none"


def render(rep: dict) -> str:
    """The report as text: one line per figure, then the ids behind it."""
    lines: list[str] = []

    def fig(f, indent="  "):
        if f.get("rows") is None:
            lines.append(f"{indent}{f.get('label', '')}: {_fmt(f['total'])}  [{_pairs(f)}]")
            return
        extra = " ".join(f"{k}={f[k]}" for k in ("layer", "category", "size_class", "layers") if k in f)
        if not f["rows"]:
            lines.append(f"{indent}{f['label']} {extra}: no rows")
            return
        lo, hi = f["interval"]
        lines.append(f"{indent}{f['label']} {extra}: {_fmt(f['numerator']['total'])} of {_fmt(f['denominator']['total'])} = "
                     f"{100 * f['value']:.1f} %, 95 % interval {100 * lo:.1f} - {100 * hi:.1f} % ({f['method']})")
        lines.append(f"{indent}  counted: [{_pairs(f['numerator'])}]  of: [{_pairs(f['denominator'])}]")

    def count(label, t, indent="  "):
        lines.append(f"{indent}{label}: {_fmt(t['total'])}  [{_pairs(t)}]")

    h = rep["header"]
    lines += [f"ai-output-evals {h['package_version']} review report; dataset {h['dataset']}; records.jsonl sha256 {h['records_sha256']}",
              f"records {h['records']}; reconstructed records {'included' if h['reconstructed_included'] else 'left out'}; ancestry: {h['ancestry']}"]
    for name, lay in rep["layers"].items():
        lines.append(f"layer {name} (rank {lay['rank']})")
        count("findings raised", lay["raised"])
        for c, t in lay["by_category"].items():
            if t["total"]:
                count(f"in {c}{' (not judgeable: no precision)' if c in lay['non_judgeable'] else ''}", t, "    ")
        for k in ("precision", "keep_precision", "drop_precision", "share_kept", "recall", "estimated_recall"):
            if k in lay:
                fig(lay[k])
        for k in ("unsure", "pending", "taste", "undrawn", "unaudited"):
            if lay[k]["ids"]:
                count(k, lay[k])
        if lay["recall"]["rows"]:
            lines.append(f"  recall is {lay['recall']['bound']}")
    if rep["escapes"]:
        lines.append("escapes")
        for e in rep["escapes"]:
            lines.append(f"  {e['id']}: {e['kind']}, weight {_fmt(e['weight'])}; passes that looked: {', '.join(e['passes']) or 'none'}")
    if rep["agreement"]:
        lines.append("agreement between layers")
        for a in rep["agreement"]:
            lines.append(f"  {a['layers'][0]} and {a['layers'][1]}: both raised {_fmt(a['share_both_raised'])} of the keys either raised "
                         f"({_fmt(a['shared']['total'])} of {_fmt(a['raised_by_either']['total'])}); kappa {_fmt(a['kappa'])}, AC1 "
                         f"{_fmt(a['statistics']['ac1'])}, alpha {_fmt(a['statistics']['krippendorff_alpha'])} over {a['cells']} cells")
            iv = a["statistics"]["intervals"]
            lines.append("    95 % intervals: " + ", ".join(f"{n.replace('_', ' ')} {_ivfmt(iv[n])}" for n in iv) + f"; raised share {_fmt(a['raised_share'][0])} and {_fmt(a['raised_share'][1])}")
            for name, key in (("known defect units", "known_units"), ("seeds", "seeds")):
                t = a["statistics"][key]
                lines.append(f"    {name}: both caught {_fmt(t['caught_by_both']['total'])}, only {a['layers'][0]} {_fmt(t['caught_by_first_only']['total'])}, "
                             f"only {a['layers'][1]} {_fmt(t['caught_by_second_only']['total'])}, both missed {_fmt(t['missed_by_both']['total'])}; "
                             f"joint misses over expected {_fmt(t['observed_over_expected'])}")
    if rep["calibration"]:
        lines.append("calibration")
        for c in rep["calibration"]:
            lines.append(f"  {c['layer']} {c['confidence_kind']} {c['of']}: error {_fmt(c['error'])}; "
                         + "; ".join(f"{b['low']:.1f}: weight {_fmt(b['weight']['total'])} conf {_fmt(b['confidence'])} right {_fmt(b['share'])}" for b in c["bins"]))
            st = c["statistics"]
            lines.append(f"    Brier {_fmt(st['brier']['value'])} {_ivfmt(st['brier']['interval'])}; miscalibration {_fmt(st['corp']['miscalibration'])} - "
                         f"discrimination {_fmt(st['corp']['discrimination'])} + uncertainty {_fmt(st['corp']['uncertainty'])}; "
                         f"error {_fmt(st['ece']['value'])} on {st['ece']['bins']} equal-count bins, where perfect calibration gives "
                         f"{_ivfmt(st['ece']['perfect_calibration_range'])}")
            if "miss_by_fifth" in st:
                m = st["miss_by_fifth"]
                lines.append("    owner called a defect, by fifth of confidence: " + "; ".join(
                    f"{_fmt(f['confidence'][0])}-{_fmt(f['confidence'][1])}: {_fmt(f['value'])} {_ivfmt(f['interval'])}" for f in m["fifths"])
                    + f"; falls steadily: {m['falls_steadily']}")
            d = st["discrimination"]
            lines.append(f"    AUROC {_fmt(d['auroc']['value'])} {_ivfmt(d['auroc']['interval'])}; average precision "
                         f"{_fmt(d['average_precision']['value'])} {_ivfmt(d['average_precision']['interval'])}; risk at coverage: "
                         + ", ".join(f"{_fmt(x['coverage'])}: {_fmt(x['risk'])}" for x in d["risk_coverage"]))
    if rep["work_saved"]:
        lines.append("work saved at each cutoff (none is chosen)")
        for w in rep["work_saved"]:
            lines.append(f"  {w['layer']} {w['confidence_kind']} >= {w['cutoff']}: accepted {_fmt(w['accepted']['total'])}, fine among them "
                         f"{_fmt(w['of_them_fine']['total'])}, miss rate {_fmt(w['miss_rate'])}, upper bound {_fmt(w['miss_rate_upper_bound'])} "
                         f"({w['bound_method']}), owner's time {_fmt(w['time_open_ms']['total'] / 60000)} min, defects below {_fmt(w['defects_below_cutoff']['total'])}")
    for c in rep["cutoff_choice"]:
        lines.append(f"chosen cutoff, {c['layer']} {c['confidence_kind']}: {_fmt(c['cutoff'])} for a miss rate of at most {c['miss_target']} "
                     f"({c['method']}); tested: " + ", ".join(f"{t['cutoff']}: bound {_fmt(t['upper_bound'])}" for t in c["tested"]))
    oa = rep["owner_agreement"]
    lines.append("owner's agreement with their own earlier calls on repeat questions")
    for name, g in (("all", oa["all"]), *oa["by_basis"].items()):
        lines.append(f"  {name}: {_fmt(g['repeats']['total'])} repeats; kappa {_fmt(g['kappa'])}, AC1 {_fmt(g['ac1'])}" + (f"; note: {g['note']}" if g["note"] else ""))
        fig(g["agreement"], "    ")
    for a in rep["arms"]:
        lines.append(f"arm {a['arm']}")
        fig(a["precision"])
        for k in ("keep_precision", "drop_precision"):
            if k in a:
                fig(a[k])
        for f in a["seeds"]:
            fig(f)
    f = rep["flags_shown"]
    lines.append("flags shown")
    for k in ("flags_shown_verdicts", "revising", "changed", "changed_to_defect", "changed_to_fine"):
        count(k.replace("_", " "), f[k])
    for x in f["owner_accuracy_on_seeds_by_layers"]:
        fig(x)
    if f["median_time_open_ms_by_question_form"]:
        lines.append(f"  median time open (ms) by question form: {f['median_time_open_ms_by_question_form']}")
    if rep["seeds"]:
        lines.append("seeds (never in a figure above)")
        for x in rep["seeds"]:
            fig(x)
    return "\n".join(lines) + "\n"


def write_json(rep: dict, path) -> None:
    Path(path).write_text(json.dumps(rep, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
