"""Run-to-run comparison against a committed baseline. Pure Python.

A run file (``ai-output-evals run`` writes it) holds one row per case, condition and repeat. A baseline summarises a
run as a mean and spread per condition, case and score, and keeps each repeat's own value. ``compare``
judges each (condition, score) once over all the cases both sides hold, with a shuffle test that moves values
between baseline and run only within a case, and calls it worse or better only when p < 0.01 and the change
exceeds the tolerance (ADR-0007). A baseline without per-repeat values is judged case by case against twice
the larger spread. Scores whose versions differ are never compared, and neither are everyday cases with
held-out cases (ADR-0005).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import random
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .runner import set_name
from .scorers import SCORERS

RUN_SCHEMA = "ai-output-evals-run-1"
BASELINE_SCHEMA = "ai-output-evals-baseline-1"

ALPHA = 0.01
# Count every labeling when there are at most this many, and draw this many random ones otherwise.
SHUFFLES = 10_000
_TIE = 1e-12  # float noise between sums of the same values in another order
NO_VALUES_NOTE = "the baseline has no per-repeat values; rebuild it to use the shuffle test"


class CompareError(Exception):
    pass


def summarise(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    groups: dict[tuple[str, str, str], list[float]] = {}
    for r in rows:
        for score, v in r.get("scores", {}).items():
            if v is not None:
                groups.setdefault((r.get("condition", ""), r["case"], score), []).append(float(v))
    return {
        k: {"mean": statistics.fmean(v), "sd": statistics.stdev(v) if len(v) > 1 else 0.0, "n": len(v), "values": v}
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


def mean_change(pools: list[tuple[list[float], list[float]]]) -> float:
    """The mean over cases of (run mean - baseline mean). Each pool is one case's (baseline, run) values."""
    return sum(sum(y) / len(y) - sum(x) / len(x) for x, y in pools) / len(pools)


def labelings(pools: list[tuple[list[float], list[float]]]) -> int:
    """The number of ways to deal each case's values into a baseline and a run of the sizes seen."""
    return math.prod(math.comb(len(x) + len(y), len(y)) for x, y in pools)


def smallest_p(pools: list[tuple[list[float], list[float]]]) -> float:
    """The lowest p any data of these sizes can reach. With equal sizes in every case, swapping all the labels
    gives the same change with its sign turned, so two labelings are always as extreme as the observed one."""
    ties = 2 if all(len(x) == len(y) for x, y in pools) else 1
    return ties / labelings(pools)


def shuffle_p(pools: list[tuple[list[float], list[float]]], exact_limit: int = SHUFFLES) -> float:
    """Two-sided p of the mean change, shuffling baseline and run labels within each case only (ADR-0007)."""
    observed = abs(mean_change(pools)) - _TIE
    total = labelings(pools)
    if total <= exact_limit:
        per_case = []
        for x, y in pools:
            z = x + y
            s = sum(z)
            per_case.append(
                [t / len(y) - (s - t) / len(x) for t in (sum(z[i] for i in c) for c in itertools.combinations(range(len(z)), len(y)))]
            )
        hits = sum(abs(sum(d) / len(pools)) >= observed for d in itertools.product(*per_case))
        return hits / total
    rng = random.Random(0)
    split = [(x + y, len(x), len(y), sum(x + y)) for x, y in pools]
    hits = 0
    for _ in range(SHUFFLES):
        t = 0.0
        for z, n_base, n_run, s in split:
            # A random run group of the size seen; the rest is the baseline.
            picked = sum(rng.sample(z, n_run))
            t += picked / n_run - (s - picked) / n_base
        hits += abs(t / len(split)) >= observed
    return (hits + 1) / (SHUFFLES + 1)


@dataclass
class Change:
    condition: str
    case: str
    score: str
    baseline: float
    run: float
    delta: float
    band: float
    status: str  # worse | better | same | missing | moved | new | detail (a case under a Verdict)
    prompt_changed: bool = False  # the program's prompt hash differs from the baseline's (worse or better only)
    case_changed: bool = False  # the case files or answer key differ from the baseline's (worse or better only)


@dataclass
class Verdict:
    """One score in one condition, judged over every case both sides hold."""

    condition: str
    score: str
    delta: float
    p: float | None  # None when too few repeats make p < 0.01 impossible, or the change is within the tolerance
    status: str  # worse | better | same | cant_tell
    cases: list[Change] = field(default_factory=list)
    prompt_changed: bool = False
    case_changed: bool = False


def _marks(item: Change | Verdict) -> str:
    mark = "; prompt changed since the baseline" if item.prompt_changed else ""
    return mark + ("; case changed since the baseline" if item.case_changed else "")


@dataclass
class Report:
    changes: list[Change]  # missing, moved and new cases, and every case of a score without per-repeat values
    errors: list[dict[str, Any]] = field(default_factory=list)
    held_out: bool = False
    verdicts: list[Verdict] = field(default_factory=list)
    no_values: bool = False

    @property
    def worse(self) -> list[Change | Verdict]:
        return [v for v in self.verdicts if v.status == "worse"] + [
            c for c in self.changes if c.status in ("worse", "missing")
        ]

    @property
    def ok(self) -> bool:
        return not self.worse and not self.errors

    def text(self) -> str:
        lines = []
        for v in self.verdicts:
            if v.status == "same":
                continue
            what = f"{v.condition or '-'} / {v.score}"
            over = f"change {v.delta:+.4g} over {len(v.cases)} case{'' if len(v.cases) == 1 else 's'}"
            if v.status == "cant_tell":
                lines.append(f"CAN'T TELL {what}: too few repeats ({over})")
                continue
            lines.append(f"{v.status.upper():8} {what}: {over} (p {v.p:.4f}{_marks(v)})")
            for c in v.cases:
                lines.append(f"    {c.case}: {c.baseline:.4g} -> {c.run:.4g} (change {c.delta:+.4g}{_marks(c)})")
        for c in self.changes:
            if c.status == "same":
                continue
            what = f"{c.condition or '-'} / {c.case} / {c.score}"
            if c.status == "moved":
                lines.append(f"{c.status.upper():8} {what}: in the other set now")
            elif c.status in ("missing", "new"):
                lines.append(f"{c.status.upper():8} {what}")
            else:
                lines.append(
                    f"{c.status.upper():8} {what}: {c.baseline:.4g} -> {c.run:.4g} (change {c.delta:+.4g}, noise band {c.band:.4g}{_marks(c)})"
                )
        for e in self.errors:
            lines.append(f"ERROR    {e['condition'] or '-'} / {e['case']} / repeat {e['repeat']}: {e['error']}")
        judged: list[Change | Verdict] = [*self.verdicts, *self.changes]
        same = sum(c.status == "same" for c in judged)
        moved = sum(c.prompt_changed for c in judged)
        extra = f", {moved} moved with a changed prompt" if moved else ""
        case_moved = sum(c.case_changed for c in judged)
        if case_moved:
            extra += f", {case_moved} moved with a changed case"
        gone = sum(c.status == "moved" for c in judged)
        if gone:
            extra += f", {gone} moved to the other set"
        unsure = sum(c.status == "cant_tell" for c in judged)
        unsure_text = f", {unsure} can't tell" if unsure else ""
        prefix = "held-out cases: " if self.held_out else ""
        lines.append(f"{prefix}{len(self.worse)} worse, {sum(c.status == 'better' for c in judged)} better, {same} unchanged{unsure_text}, {len(self.errors)} rows with errors (left out of the averages){extra}")
        if moved:
            lines.append("rebuild the baseline if the prompt change was intended")
        if case_moved:
            lines.append("rebuild the baseline, or rescore the kept outputs, if the case change was intended")
        if gone:
            lines.append("rebuild the baseline to drop cases that moved to the other set")
        if self.no_values:
            lines.append(NO_VALUES_NOTE)
        return "\n".join(lines)


def _judge(
    condition: str, score: str, pools: list[tuple[list[float], list[float]]], cases: list[Change],
    higher_is_better: bool, tolerance: float,
) -> Verdict:
    delta = mean_change(pools)
    p = None
    if abs(delta) <= tolerance + _TIE:
        status = "same"
    elif smallest_p(pools) >= ALPHA:
        status = "cant_tell"
    else:
        p = shuffle_p(pools)
        if p >= ALPHA:
            status = "same"
        else:
            status = "better" if (delta > 0) == higher_is_better else "worse"
    verdict = Verdict(condition, score, delta, p, status, cases)
    if status in ("worse", "better"):
        verdict.prompt_changed = any(c.prompt_changed for c in cases)
        verdict.case_changed = any(c.case_changed for c in cases)
    else:
        for c in cases:
            c.prompt_changed = c.case_changed = False
    return verdict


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
    # A score with any entry that lacks per-repeat values keeps the band rule for all its cases.
    banded = {(e["condition"], e["score"]) for e in baseline["entries"] if not e.get("values")}
    tested: dict[tuple[str, str], list[tuple[list[float], list[float], Change]]] = {}
    for e in baseline["entries"]:
        key = (e["condition"], e["case"], e["score"])
        seen.add(key)
        cur = now.get(key)
        if cur is None:
            status = "moved" if e["case"] in moved else "missing"
            changes.append(Change(*key, e["mean"], float("nan"), float("nan"), 0.0, status))
            continue
        delta = cur["mean"] - e["mean"]
        old_h, new_h = e.get("prompt_hashes") or [], now_hashes.get(key[:2], [])
        prompt_changed = bool(old_h) and bool(new_h) and old_h != new_h
        old_c, new_c = e.get("case_hashes") or [], now_cases.get(key[:2], [])
        case_changed = bool(old_c) and bool(new_c) and old_c != new_c
        group = (e["condition"], e["score"])
        if group not in banded:
            detail = Change(*key, e["mean"], cur["mean"], delta, float("nan"), "detail", prompt_changed, case_changed)
            tested.setdefault(group, []).append((list(e["values"]), cur["values"], detail))
            continue
        band = max(tolerance, 2 * max(e["sd"], cur["sd"]))
        if abs(delta) <= band:
            status = "same"
        elif (delta > 0) == hib[e["score"]]:
            status = "better"
        else:
            status = "worse"
        flagged = status in ("worse", "better")
        changes.append(Change(*key, e["mean"], cur["mean"], delta, band, status, flagged and prompt_changed, flagged and case_changed))
    verdicts = [
        _judge(condition, score, [(x, y) for x, y, _ in items], [c for _, _, c in items], hib[score], tolerance)
        for (condition, score), items in tested.items()
    ]
    for key in sorted(set(now) - seen):
        changes.append(Change(*key, float("nan"), now[key]["mean"], float("nan"), 0.0, "new"))
    return Report(changes, error_rows(run["rows"]), held_out, verdicts, bool(banded))


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
