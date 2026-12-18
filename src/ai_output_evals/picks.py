"""Metrics for a model that picks one labeled answer with a confidence, over every row at once.

Pure Python. The command is ``ai-output-evals picks``; each metric is defined in docs/picks.md and
the choice of definitions in D-008.
"""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# The lower edges of the calibration bins after the first. i / 10 is the same float as the written
# cutoff (0.7), which int(confidence * 10) would not promise.
_EDGES = [i / 10 for i in range(1, 10)]


class PicksError(Exception):
    pass


@dataclass
class Row:
    id: str
    label: str
    right: frozenset[str]
    probs: dict[str, dict[str, float]]


@dataclass
class Data:
    rows: list[Row]
    variants: list[str]
    options: dict[str, list[str]]  # per variant, in the first line's order
    unpicked: list[str]  # labeled ids with no line in the picks file


@dataclass
class Cutoff:
    settled: int
    right: int
    wrong: int
    left: int
    overruled: int | None


@dataclass
class Bin:
    low: float
    rows: float  # a row count, or a weight sum for weighted rows
    confidence: float
    share: float


def _lines(path) -> list[str]:
    try:
        return Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as e:
        raise PicksError(f"cannot read {path}: {e}") from e


def read_ids(path) -> list[str]:
    return [line.strip() for line in _lines(path) if line.strip()]


def _read_labels(path) -> dict[str, str]:
    labels: dict[str, str] = {}
    for n, line in enumerate(_lines(path), 1):
        parts = line.split()
        if not parts:
            continue
        if len(parts) != 2:
            raise PicksError(f"{path} line {n}: expected 'id label'")
        if parts[0] in labels:
            raise PicksError(f"{path}: row {parts[0]}: listed twice")
        labels[parts[0]] = parts[1]
    return labels


def _read_picks(path) -> list[tuple[str, dict]]:
    """Each line's id and variants. A key whose value is not an object is ignored."""
    found: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for n, line in enumerate(_lines(path), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            row_id = str(obj["id"])
        except (ValueError, TypeError, KeyError) as e:
            raise PicksError(f"{path} line {n}: not a JSON object with an id") from e
        if row_id in seen:
            raise PicksError(f"row {row_id}: listed twice")
        seen.add(row_id)
        found.append((row_id, {k: v for k, v in obj.items() if k != "id" and isinstance(v, dict)}))
    if not found:
        raise PicksError(f"{path} holds no rows")
    return found


def _check_probs(row_id: str, variant: str, probs: dict) -> None:
    if not probs:
        raise PicksError(f"row {row_id}: {variant} has no options")
    for option, p in probs.items():
        if isinstance(p, bool) or not isinstance(p, (int, float)) or math.isnan(p):
            raise PicksError(f"row {row_id}: {variant}: probability of {option} is not a number")
        # The slack allows for a softmax computed in single precision.
        if not 0 <= p <= 1 + 1e-6:
            raise PicksError(f"row {row_id}: {variant}: probability of {option} is not between 0 and 1")


def load(picks_path, labels_path, accept: dict[str, list[str]] | None = None) -> Data:
    accept = accept or {}
    labels = _read_labels(labels_path)
    lines = _read_picks(picks_path)
    variants = list(dict.fromkeys(k for _, found in lines for k in found))
    if not variants:
        raise PicksError(f"{picks_path}: no line holds a variant")
    options: dict[str, list[str]] = {}
    for row_id, found in lines:
        for v in variants:
            if v not in found:
                raise PicksError(f"row {row_id}: variant {v} is missing")
            _check_probs(row_id, v, found[v])
            first = options.setdefault(v, list(found[v]))
            if set(found[v]) != set(first):
                raise PicksError(f"row {row_id}: {v} has options {', '.join(found[v])}, but other rows have {', '.join(first)}")
    known = {o for names in options.values() for o in names}
    for label, names in accept.items():
        for name in names:
            if name not in known:
                raise PicksError(f"--accept {label}: {name} is not an option")
    rows = []
    for row_id, found in lines:
        if row_id not in labels:
            raise PicksError(f"row {row_id}: no label in {labels_path}")
        label = labels[row_id]
        right = accept.get(label, [label])
        if not set(right) <= known:
            raise PicksError(f"row {row_id}: label {label} is not an option; say which are right with --accept")
        rows.append(Row(row_id, label, frozenset(right), {v: found[v] for v in variants}))
    picked = {r.id for r in rows}
    return Data(rows, variants, options, [i for i in labels if i not in picked])


def pick(probs: dict[str, float]) -> tuple[str, float]:
    """The most probable option, the first in the line's order on a tie, and its probability."""
    option = max(probs, key=probs.__getitem__)
    return option, probs[option]


def _need(data: Data, variant: str) -> None:
    if variant not in data.variants:
        raise PicksError(f"no variant {variant}; the variants are {', '.join(data.variants)}")


def _need_same_options(data: Data, first: str, second: str) -> None:
    _need(data, first)
    _need(data, second)
    if set(data.options[first]) != set(data.options[second]):
        raise PicksError(f"{first} and {second} do not have the same options")


def average(data: Data, name: str, first: str, second: str) -> None:
    """Add a variant: per option, the mean of two variants' probabilities, in the first one's order."""
    _need_same_options(data, first, second)
    if name in data.variants:
        raise PicksError(f"--average {name}: that variant already exists")
    for r in data.rows:
        a, b = r.probs[first], r.probs[second]
        r.probs[name] = {o: (a[o] + b[o]) / 2 for o in a}
    data.variants.append(name)
    data.options[name] = list(data.options[first])


def at_cutoff(data: Data, variant: str, cutoff: float, default: str | None) -> Cutoff:
    settled = [(r, option) for r in data.rows for option, conf in [pick(r.probs[variant])] if conf >= cutoff]
    right = sum(option in r.right for r, option in settled)
    overruled = None
    if default is not None:
        overruled = sum(r.right == {default} and option != default for r, option in settled)
    return Cutoff(len(settled), right, len(settled) - right, len(data.rows) - len(settled), overruled)


def bin_index(confidence: float) -> int:
    """Which of the ten bins holds a confidence: 0 for [0.0, 0.1) up to 9 for [0.9, 1.0]."""
    return bisect_right(_EDGES, confidence)


def calibration_bins(rows: list[tuple[float, bool, float]]) -> tuple[list[Bin], float | None]:
    """Ten bins and the calibration error over ``(confidence, right, weight)`` rows; only the bins that hold rows.

    A bin's ``rows`` is the sum of its weights, so weight 1 gives row counts. No rows give no bins and no error.
    """
    bins: dict[int, list[tuple[float, bool, float]]] = {}
    for row in rows:
        bins.setdefault(bin_index(row[0]), []).append(row)
    out = []
    for i, b in sorted(bins.items()):
        total = sum(w for _, _, w in b)
        out.append(Bin(i / 10, total, sum(c * w for c, _, w in b) / total, sum(ok * w for _, ok, w in b) / total))
    return out, (calibration_error(out) if out else None)


def calibration(data: Data, variant: str) -> list[Bin]:
    """Ten bins, [0.0, 0.1) to [0.9, 1.0]; only the bins that hold rows."""
    rows = []
    for r in data.rows:
        option, conf = pick(r.probs[variant])
        rows.append((conf, option in r.right, 1))
    return calibration_bins(rows)[0]


def calibration_error(bins: list[Bin]) -> float:
    """The gap between confidence and share right in each bin, weighted by the bin's rows."""
    return sum(b.rows * abs(b.share - b.confidence) for b in bins) / sum(b.rows for b in bins)


def top(data: Data, variant: str, option: str, budget: int, lowest: bool = False) -> list[str]:
    """The ids of the first ``budget`` rows ranked by one option's probability; file order on ties."""
    sign = 1 if lowest else -1
    return [r.id for r in sorted(data.rows, key=lambda r: sign * r.probs[variant][option])[:budget]]


def same_pick(data: Data, first: str, second: str) -> int:
    _need_same_options(data, first, second)
    return sum(pick(r.probs[first])[0] == pick(r.probs[second])[0] for r in data.rows)


def _counts(counts: Counter) -> str:
    return ", ".join(f"{k} {n}" for k, n in counts.items())


def report(
    data: Data,
    default: str | None = None,
    cutoffs: tuple[float, ...] = (0.0, 0.5, 0.7, 0.9),
    rules: list[tuple[str, list[str]]] = (),
    budget: int | None = None,
    tally: list[str] | None = None,
    order_pairs: list[tuple[str, str]] = (),
) -> str:
    """The text report. A rule is a name and the ids it shows."""
    if default is not None:
        for v in data.variants:
            if default not in data.options[v]:
                raise PicksError(f"--default {default} is not an option of {v}")
    labels = {r.id: r.label for r in data.rows}
    totals = Counter(dict(Counter(labels.values()).most_common()))
    out = [f"rows {len(data.rows)}: {_counts(totals)}"]
    if default is not None:
        out.append(f"always '{default}': right {sum(default in r.right for r in data.rows)}")

    for v in data.variants:
        out += ["", v, f"  picks: {_counts(Counter(pick(r.probs[v])[0] for r in data.rows))}"]
        for cutoff in cutoffs:
            c = at_cutoff(data, v, cutoff, default)
            share = f"{c.right / c.settled:.0%}" if c.settled else "n/a"
            overruled = "" if c.overruled is None else f", default overruled {c.overruled}"
            out.append(f"  cutoff {cutoff}: settled {c.settled}, right {c.right} ({share}), wrong {c.wrong}{overruled}, left {c.left}")
        bins = calibration(data, v)
        out.append("  calibration:")
        for b in bins:
            high = "1.0]" if b.low == 0.9 else f"{round(b.low + 0.1, 1)})"
            out.append(f"    [{b.low}, {high}: rows {b.rows}, mean confidence {b.confidence:.3f}, right {b.share:.0%}")
        out.append(f"    expected calibration error {calibration_error(bins):.4f}")

    if order_pairs:
        out.append("")
    for first, second in order_pairs:
        out.append(f"same pick with options swapped ({first}, {second}): {same_pick(data, first, second)}/{len(data.rows)}")

    shown = []
    for name, ids in rules:
        present = [i for i in dict.fromkeys(ids) if i in labels]
        unknown = [i for i in ids if i not in labels and i not in data.unpicked]
        if unknown:
            raise PicksError(f"--rule {name}: row {unknown[0]} has no label")
        shown.append((name, present))
    if budget is None and shown:
        budget = len(shown[0][1])
    if budget is None:
        return "\n".join(out) + "\n"

    groups = tally or list(totals)
    for group in groups:
        for label in group.split("+"):
            if label not in totals:
                raise PicksError(f"--tally {group}: no row is labeled {label}")

    def counted(ids: list[str]) -> str:
        found = Counter(labels[i] for i in ids)
        return f"{len(ids)} rows: " + ", ".join(f"{g} {sum(found[x] for x in set(g.split('+')))}" for g in groups)

    lines = list(shown)
    # One order of the options for every variant: the first variant's, then any it lacks.
    order = list(dict.fromkeys(o for v in data.variants for o in data.options[v]))
    for v in data.variants:
        # Low confidence in the default first, then high confidence in each other option.
        if default is not None:
            lines.append((f"{v} lowest P({default})", top(data, v, default, budget, lowest=True)))
        lines += [(f"{v} highest P({o})", top(data, v, o, budget)) for o in order if o in data.options[v] and o != default]
    width = max(len(name) for name, _ in lines)
    out += ["", f"review budget {budget}"]
    out += [f"  {name:{width}}  {counted(ids)}" for name, ids in lines]
    return "\n".join(out) + "\n"
