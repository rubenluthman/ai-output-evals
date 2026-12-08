"""Run-to-run comparison against a committed baseline. Pure Python.

A run file (``ai-output-evals run`` writes it) holds one row per case, condition and repeat. A baseline summarises a
run as a mean and spread per condition, case and score. ``compare`` flags a case as worse only when the
change exceeds both the tolerance and twice the larger spread seen in either run, so repeat noise is not
reported as change. Scores whose versions differ are never compared, and neither are everyday cases with
held-out cases (ADR-0005).
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .runner import set_name
from .scorers import SCORERS

RUN_SCHEMA = "ai-output-evals-run-1"
BASELINE_SCHEMA = "ai-output-evals-baseline-1"


class CompareError(Exception):
    pass


def summarise(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, float]]:
    groups: dict[tuple[str, str, str], list[float]] = {}
    for r in rows:
        for score, v in r.get("scores", {}).items():
            if v is not None:
                groups.setdefault((r.get("condition", ""), r["case"], score), []).append(float(v))
    return {
        k: {"mean": statistics.fmean(v), "sd": statistics.stdev(v) if len(v) > 1 else 0.0, "n": len(v)}
        for k, v in groups.items()
    }


def error_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows whose program failed. They carry no scores, so the averages leave them out; report them beside."""
    return [
        {"condition": r.get("condition", ""), "case": r["case"], "repeat": r.get("repeat"), "error": r["error"]}
        for r in rows
        if r.get("error")
    ]


def prompt_hashes(rows: list[dict[str, Any]]) -> dict[tuple[str, str], list[str]]:
    """Distinct program prompt hashes per (condition, case), from rows without an error. Sorted."""
    groups: dict[tuple[str, str], set[str]] = {}
    for r in rows:
        if r.get("error"):
            continue
        h = ((r.get("provenance") or {}).get("program") or {}).get("prompt_hash")
        groups.setdefault((r.get("condition", ""), r["case"]), set())
        if h is not None:
            groups[(r.get("condition", ""), r["case"])].add(str(h))
    return {k: sorted(v) for k, v in groups.items()}


def case_fingerprint(row: dict[str, Any]) -> str | None:
    """SHA-256 of the case files' hashes and the answer key's hash together (ADR-0006).

    None when the row has no ``input_sha256`` to start from. A row from before ``answer_key_sha256``
    counts as having no key.
    """
    inputs = (row.get("provenance") or {}).get("input_sha256")
    if not isinstance(inputs, dict):
        return None
    canon = json.dumps(
        {"input_sha256": inputs, "answer_key_sha256": row.get("answer_key_sha256")},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def case_hashes(rows: list[dict[str, Any]]) -> dict[tuple[str, str], list[str]]:
    """Distinct case fingerprints per (condition, case), from rows without an error. Sorted."""
    groups: dict[tuple[str, str], set[str]] = {}
    for r in rows:
        if r.get("error"):
            continue
        h = case_fingerprint(r)
        groups.setdefault((r.get("condition", ""), r["case"]), set())
        if h is not None:
            groups[(r.get("condition", ""), r["case"])].add(h)
    return {k: sorted(v) for k, v in groups.items()}


def make_baseline(run: dict[str, Any], outputs: dict[str, str] | None = None) -> dict[str, Any]:
    """``outputs`` is {"file": name, "sha256": hash} of the kept outputs file, when there is one."""
    if run.get("schema") != RUN_SCHEMA:
        raise CompareError("not an ai-output-evals run file")
    hashes = prompt_hashes(run["rows"])
    cases = case_hashes(run["rows"])
    entries = [
        {
            "condition": c,
            "case": case,
            "score": s,
            **stats,
            "prompt_hashes": hashes.get((c, case), []),
            "case_hashes": cases.get((c, case), []),
        }
        for (c, case, s), stats in sorted(summarise(run["rows"]).items())
    ]
    if not entries:
        # An empty baseline would pass every later run.
        raise CompareError("cannot make a baseline: no row in the run has scores without an error")
    versions = run["scorer_versions"]
    base: dict[str, Any] = {
        "schema": BASELINE_SCHEMA,
        "scorer_versions": versions,
        "held_out": bool(run.get("held_out")),
        "higher_is_better": {n: SCORERS[n].higher_is_better for n in versions if n in SCORERS},
        "entries": entries,
    }
    if outputs:
        base["outputs"] = dict(outputs)
    return base


@dataclass
class Change:
    condition: str
    case: str
    score: str
    baseline: float
    run: float
    delta: float
    band: float
    status: str  # worse | better | same | missing | moved | new
    prompt_changed: bool = False  # the program's prompt hash differs from the baseline's (worse or better only)
    case_changed: bool = False  # the case files or answer key differ from the baseline's (worse or better only)


@dataclass
class Report:
    changes: list[Change]
    errors: list[dict[str, Any]] = field(default_factory=list)
    held_out: bool = False

    @property
    def worse(self) -> list[Change]:
        return [c for c in self.changes if c.status in ("worse", "missing")]

    @property
    def ok(self) -> bool:
        return not self.worse and not self.errors

    def text(self) -> str:
        lines = []
        for c in self.changes:
            if c.status == "same":
                continue
            what = f"{c.condition or '-'} / {c.case} / {c.score}"
            if c.status == "moved":
                lines.append(f"{c.status.upper():8} {what}: in the other set now")
            elif c.status in ("missing", "new"):
                lines.append(f"{c.status.upper():8} {what}")
            else:
                mark = "; prompt changed since the baseline" if c.prompt_changed else ""
                mark += "; case changed since the baseline" if c.case_changed else ""
                lines.append(
                    f"{c.status.upper():8} {what}: {c.baseline:.4g} -> {c.run:.4g} (change {c.delta:+.4g}, noise band {c.band:.4g}{mark})"
                )
        for e in self.errors:
            lines.append(f"ERROR    {e['condition'] or '-'} / {e['case']} / repeat {e['repeat']}: {e['error']}")
        same = sum(c.status == "same" for c in self.changes)
        moved = sum(c.prompt_changed for c in self.changes)
        extra = f", {moved} moved with a changed prompt" if moved else ""
        case_moved = sum(c.case_changed for c in self.changes)
        if case_moved:
            extra += f", {case_moved} moved with a changed case"
        gone = sum(c.status == "moved" for c in self.changes)
        if gone:
            extra += f", {gone} moved to the other set"
        prefix = "held-out cases: " if self.held_out else ""
        lines.append(f"{prefix}{len(self.worse)} worse, {sum(c.status == 'better' for c in self.changes)} better, {same} unchanged, {len(self.errors)} rows with errors (left out of the averages){extra}")
        if moved:
            lines.append("rebuild the baseline if the prompt change was intended")
        if case_moved:
            lines.append("rebuild the baseline, or rescore the kept outputs, if the case change was intended")
        if gone:
            lines.append("rebuild the baseline to drop cases that moved to the other set")
        return "\n".join(lines)


def compare(run: dict[str, Any], baseline: dict[str, Any], tolerance: float = 0.0) -> Report:
    if run.get("schema") != RUN_SCHEMA or baseline.get("schema") != BASELINE_SCHEMA:
        raise CompareError("expected an ai-output-evals run file and an ai-output-evals baseline file")
    # inf would hide every change and nan would flag identical runs as worse.
    if not (math.isfinite(tolerance) and tolerance >= 0):
        raise CompareError(f"tolerance must be a finite number of zero or more; got {tolerance!r}")
    held_out, base_held_out = bool(run.get("held_out")), bool(baseline.get("held_out"))
    if held_out != base_held_out:
        raise CompareError(
            f"the run holds the {set_name(held_out)} cases but the baseline holds the {set_name(base_held_out)} "
            f"cases; compare it with a baseline of {set_name(held_out)} cases"
        )
    for name, version in baseline["scorer_versions"].items():
        if run["scorer_versions"].get(name) != version:
            raise CompareError(
                f"scorer {name!r} is version {run['scorer_versions'].get(name)!r} in the run but "
                f"{version!r} in the baseline; regenerate the baseline"
            )
    now = summarise(run["rows"])
    now_hashes = prompt_hashes(run["rows"])
    now_cases = case_hashes(run["rows"])
    hib = baseline["higher_is_better"]
    # A case with rows in this run did run, so a score it lacks is missing, whatever left_out says.
    moved = set(run.get("left_out") or []) - {r["case"] for r in run["rows"]}
    changes: list[Change] = []
    seen = set()
    for e in baseline["entries"]:
        key = (e["condition"], e["case"], e["score"])
        seen.add(key)
        cur = now.get(key)
        if cur is None:
            status = "moved" if e["case"] in moved else "missing"
            changes.append(Change(*key, e["mean"], float("nan"), float("nan"), 0.0, status))
            continue
        delta = cur["mean"] - e["mean"]
        band = max(tolerance, 2 * max(e["sd"], cur["sd"]))
        if abs(delta) <= band:
            status = "same"
        elif (delta > 0) == hib[e["score"]]:
            status = "better"
        else:
            status = "worse"
        old_h, new_h = e.get("prompt_hashes") or [], now_hashes.get(key[:2], [])
        changed = status in ("worse", "better") and bool(old_h) and bool(new_h) and old_h != new_h
        old_c, new_c = e.get("case_hashes") or [], now_cases.get(key[:2], [])
        case_changed = status in ("worse", "better") and bool(old_c) and bool(new_c) and old_c != new_c
        changes.append(Change(*key, e["mean"], cur["mean"], delta, band, status, changed, case_changed))
    for key in sorted(set(now) - seen):
        changes.append(Change(*key, float("nan"), now[key]["mean"], float("nan"), 0.0, "new"))
    return Report(changes, error_rows(run["rows"]), held_out)


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
