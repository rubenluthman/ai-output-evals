"""Builders for review-record tests. Every item, layer and category is made up.

The fixture: layers checks (rank 1), reviewer (2) and final (3); categories cat-1 and cat-2, which an
owner can judge, and cat-3, which cannot. One wave w1 with a variant per layer, one review per layer
(r1, r2, r3) in round 1 of subject "subj". Findings f1 to f6 come from r1 on items item-a to item-f:

    f1 item-a cat-1   reviewer keeps          -> survives
    f2 item-b cat-1   reviewer drops          -> dropped
    f3 item-c cat-2   reviewer keeps, final drops -> dropped
    f4 item-d cat-3   reviewer keeps          -> survives, but cat-3 is not judgeable
    f5 item-e cat-1   reviewer drops          -> dropped
    f6 item-f cat-1   reviewer merges into f1 -> merged, one cluster with f1

r1 looked at item-a to item-h, so item-g and item-h are the items no layer raised a finding on.
"""

import hashlib
from pathlib import Path

from ai_output_evals import reviews

SHA0 = "0" * 64
ITEMS = [f"item-{c}" for c in "abcdefgh"]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def setup_record(root, dataset="pilot", **extra):
    return {
        "kind": "setup", "id": "setup-1",
        "layers": [
            {"name": "checks", "rank": 1, "confidence_kinds": ["none"]},
            {"name": "reviewer", "rank": 2, "confidence_kinds": ["stated", "none"]},
            {"name": "final", "rank": 3, "confidence_kinds": ["stated", "none"]},
        ],
        "categories": [
            {"name": "cat-1", "definition": "first kind", "threshold": "visible at a glance", "judgeable": True},
            {"name": "cat-2", "definition": "second kind", "threshold": "visible at a glance", "judgeable": True},
            {"name": "cat-3", "definition": "third kind", "threshold": "needs a measurement", "judgeable": False},
        ],
        "paths_relative_to": str(root), "item_form": "item-<letter>", "vocabulary_version": "v1",
        "location_form": "free text", "seeds": False, "dataset": dataset, **extra,
    }


def variants(prefix="v"):
    return [{"id": f"{prefix}-{layer}", "layer": layer, "model": "model-1", "prompt_sha256": None, "settings": {},
             "covers": ["cat-1", "cat-2", "cat-3"]} for layer in ("checks", "reviewer", "final")]


def wave_record(wid="w1", prefix="v", **extra):
    return {"kind": "wave", "id": wid, "variants": variants(prefix), "seed": 7, "vocabulary_version": "v1",
            "drop_rate": 0.25, "unflagged_rate": 0.25, "repeat_rate": 0.1, **extra}


def review_record(rid, layer, wave="w1", prefix="v", rnd=1, scope=None, **extra):
    return {"kind": "review", "id": rid, "wave": wave, "layer": layer, "variant": f"{prefix}-{layer}", "subject": "subj",
            "round": rnd, "covers": ["cat-1", "cat-2", "cat-3"], "model": "model-1", "settings": {}, "commit": "c1",
            "scope": ITEMS if scope is None else scope, **extra}


def build(tmp_path, name="data", dataset="pilot", root=None, **setup_extra):
    folder = tmp_path / name
    root = root or tmp_path
    reviews.append(folder, setup_record(root, dataset, **setup_extra))
    reviews.append(folder, wave_record())
    for rid, layer in (("r1", "checks"), ("r2", "reviewer"), ("r3", "final")):
        reviews.append(folder, review_record(rid, layer))
    return folder


def finding(folder, fid, item, category="cat-1", review="r1", location="x", **extra):
    return reviews.append(folder, {"kind": "finding", "id": fid, "review": review, "item": item, "category": category,
                                   "location": location, "confidence": None, "confidence_kind": "none",
                                   "claim": f"claim about {item}", **extra})


def judgment(folder, jid, review, fid, call, into=None):
    rec = {"kind": "judgment", "id": jid, "review": review, "finding": fid, "call": call, "reason": "because"}
    if call == "merge":
        rec["into"] = into
    else:
        rec.update(confidence=0.8, confidence_kind="stated")
    return reviews.append(folder, rec)


def round_one(tmp_path, **kw):
    folder = build(tmp_path, **kw)
    for fid, item, cat in (("f1", "a", "cat-1"), ("f2", "b", "cat-1"), ("f3", "c", "cat-2"),
                           ("f4", "d", "cat-3"), ("f5", "e", "cat-1"), ("f6", "f", "cat-1")):
        finding(folder, fid, f"item-{item}", cat)
    for jid, rev, fid, call in (("j1", "r2", "f1", "keep"), ("j2", "r2", "f2", "drop"), ("j3", "r2", "f3", "keep"),
                                ("j4", "r2", "f4", "keep"), ("j5", "r2", "f5", "drop"), ("j7", "r3", "f3", "drop")):
        judgment(folder, jid, rev, fid, call)
    judgment(folder, "j6", "r2", "f6", "merge", into="f1")
    return folder


def seeds_folder(tmp_path, items=("item-s",)):
    folder = tmp_path / "seeds"
    for i, item in enumerate(items):
        reviews.append(folder, {"kind": "seed", "id": f"s{i}", "wave": "w1", "item": item, "seed_kind": "defect",
                                "category": "cat-1", "location": "x", "size_class": "small",
                                "files": [{"path": "a.txt", "before_sha256": SHA0, "after_sha256": sha("x")}]})
    return folder


def lines(folder: Path, name="records.jsonl") -> list[str]:
    return (Path(folder) / name).read_text().splitlines()
