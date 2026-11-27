"""Run-to-run comparison against a committed baseline. Pure Python.

A run file (``ai-output-evals run`` writes it) holds one row per case, condition and repeat. A baseline summarises a
run as a mean and spread per condition, case and score. ``compare`` flags a case as worse only when the
change exceeds both the tolerance and twice the larger spread seen in either run, so repeat noise is not
reported as change. Scores whose versions differ are never compared.
"""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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


def make_baseline(run: dict[str, Any]) -> dict[str, Any]:
    if run.get("schema") != RUN_SCHEMA:
        raise CompareError("not an ai-output-evals run file")
    entries = [
        {"condition": c, "case": case, "score": s, **stats}
        for (c, case, s), stats in sorted(summarise(run["rows"]).items())
    ]
    versions = run["scorer_versions"]
    return {
        "schema": BASELINE_SCHEMA,
        "scorer_versions": versions,
        "higher_is_better": {n: SCORERS[n].higher_is_better for n in versions if n in SCORERS},
        "entries": entries,
    }


@dataclass
class Change:
    condition: str
    case: str
    score: str
    baseline: float
    run: float
    delta: float
    band: float
    status: str  # worse | better | same | missing | new


@dataclass
class Report:
    changes: list[Change]
    errors: list[dict[str, Any]] = field(default_factory=list)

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
            if c.status in ("missing", "new"):
                lines.append(f"{c.status.upper():8} {what}")
            else:
                lines.append(
                    f"{c.status.upper():8} {what}: {c.baseline:.4g} -> {c.run:.4g} (change {c.delta:+.4g}, noise band {c.band:.4g})"
                )
        for e in self.errors:
            lines.append(f"ERROR    {e['condition'] or '-'} / {e['case']} / repeat {e['repeat']}: {e['error']}")
        same = sum(c.status == "same" for c in self.changes)
        lines.append(f"{len(self.worse)} worse, {sum(c.status == 'better' for c in self.changes)} better, {same} unchanged, {len(self.errors)} rows with errors (left out of the averages)")
        return "\n".join(lines)


def compare(run: dict[str, Any], baseline: dict[str, Any], tolerance: float = 0.0) -> Report:
    if run.get("schema") != RUN_SCHEMA or baseline.get("schema") != BASELINE_SCHEMA:
        raise CompareError("expected an ai-output-evals run file and an ai-output-evals baseline file")
    # inf would hide every change and nan would flag identical runs as worse.
    if not (math.isfinite(tolerance) and tolerance >= 0):
        raise CompareError(f"tolerance must be a finite number of zero or more; got {tolerance!r}")
    for name, version in baseline["scorer_versions"].items():
        if run["scorer_versions"].get(name) != version:
            raise CompareError(
                f"scorer {name!r} is version {run['scorer_versions'].get(name)!r} in the run but "
                f"{version!r} in the baseline; regenerate the baseline"
            )
    now = summarise(run["rows"])
    hib = baseline["higher_is_better"]
    changes: list[Change] = []
    seen = set()
    for e in baseline["entries"]:
        key = (e["condition"], e["case"], e["score"])
        seen.add(key)
        cur = now.get(key)
        if cur is None:
            changes.append(Change(*key, e["mean"], float("nan"), float("nan"), 0.0, "missing"))
            continue
        delta = cur["mean"] - e["mean"]
        band = max(tolerance, 2 * max(e["sd"], cur["sd"]))
        if abs(delta) <= band:
            status = "same"
        elif (delta > 0) == hib[e["score"]]:
            status = "better"
        else:
            status = "worse"
        changes.append(Change(*key, e["mean"], cur["mean"], delta, band, status))
    for key in sorted(set(now) - seen):
        changes.append(Change(*key, float("nan"), now[key]["mean"], float("nan"), 0.0, "new"))
    return Report(changes, error_rows(run["rows"]))


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
