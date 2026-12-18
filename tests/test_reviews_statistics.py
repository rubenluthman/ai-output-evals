"""Tests for the report's calibration, discrimination and agreement statistics.

Each figure is checked against a well-known library (scikit-learn for the Brier score, the isotonic fit, AUROC and average
precision; ``krippendorff`` for alpha) to 1e-9, or against a value worked out by hand in the comment above it. Where a library
has no weighted or no matching form, the comment says so. Gwet's AC1 has no cross-check library here: the one that computes
it has had no release in two years, so its value is worked by hand from the formula.
"""

import random

import numpy as np
import pytest
from krippendorff import alpha as library_alpha
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from test_reviews_report import fresh, verdict, weighted
from test_reviews_support import ITEMS, finding, judgment

from ai_output_evals import reviews
from ai_output_evals.reviews import Row


def rows_of(triples):
    """Rows (confidence, right, weight), each its own cluster in one stratum."""
    return [Row(f"r{n}", bool(y), w, "s", f"r{n}", c) for n, (c, y, w) in enumerate(triples)]


def random_triples(seed, n=60):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        c = round(rng.random(), 2)  # two decimals, so confidences tie
        out.append((c, rng.random() < c * 0.8 + 0.1, rng.choice([1.0, 1.2, 2.5])))
    return out


def library_values(triples):
    c, y, w = (np.array(x, dtype=float) for x in zip(*triples))
    y = y.astype(int)
    fit = IsotonicRegression(increasing=True).fit(c, y, sample_weight=w)
    return {"brier": brier_score_loss(y, c, sample_weight=w), "auroc": roc_auc_score(y, c, sample_weight=w),
            "ap": average_precision_score(y, c, sample_weight=w), "fit": dict(zip(c, fit.predict(c)))}


def check_against_library(triples):
    want, rows = library_values(triples), rows_of(triples)
    assert reviews.brier(rows) == pytest.approx(want["brier"], abs=1e-9)
    assert reviews.auroc(rows) == pytest.approx(want["auroc"], abs=1e-9)
    assert reviews.average_precision(rows) == pytest.approx(want["ap"], abs=1e-9)
    for c, fitted, _ in reviews.corp(rows):
        assert fitted == pytest.approx(want["fit"][c], abs=1e-9)
    split = reviews.brier_split(rows)
    # The three terms add up to the Brier score the library gives.
    assert split["miscalibration"] - split["discrimination"] + split["uncertainty"] == pytest.approx(want["brier"], abs=1e-9)
    # With the isotonic fit, discrimination is also the weighted variance of the fit around the overall share right.
    den = sum(w for _, _, w in triples)
    base = sum(w * y for _, y, w in triples) / den
    var = sum(w * (want["fit"][c] - base) ** 2 for c, _, w in triples) / den
    assert split["discrimination"] == pytest.approx(var, abs=1e-9)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_each_statistic_equals_the_library_on_a_seeded_random_set(seed):
    check_against_library(random_triples(seed))


MIXED = {"s1": 0.9, "s2": 0.6, **dict(zip((f"d{i}" for i in range(1, 13)), (0.15, 0.35, 0.35, 0.55, 0.55, 0.75, 0.75, 0.95, 0.95, 0.2, 0.6, 0.8)))}


def test_each_statistic_equals_the_library_on_the_fixture_and_the_report_carries_them(tmp_path):
    folder, drawn = weighted(tmp_path, MIXED)
    rep = reviews.report(folder)
    # Inputs are rebuilt here from what the fixture sets: s1 and s2 weigh 1, each drawn drop 12 / 10 = 1.2; the owner called s1 and the
    # first three drawn drops defects and the rest fine.
    triples = [(MIXED["s1"], 1, 1.0), (MIXED["s2"], 0, 1.0)] + [(MIXED[f], int(n < 3), 1.2) for n, f in enumerate(drawn)]
    check_against_library(triples)
    want = library_values(triples)
    c = next(x for x in rep["calibration"] if (x["layer"], x["confidence_kind"], x["of"]) == ("reviewer", "stated", "findings"))["statistics"]
    assert c["brier"]["value"] == pytest.approx(want["brier"], abs=1e-9)
    assert c["discrimination"]["auroc"]["value"] == pytest.approx(want["auroc"], abs=1e-9)
    assert c["discrimination"]["average_precision"]["value"] == pytest.approx(want["ap"], abs=1e-9)
    curve = sorted((p["confidence"], p["fitted"]) for p in c["corp"]["curve"])
    assert [x for pair in curve for x in pair] == pytest.approx([float(x) for pair in sorted(want["fit"].items()) for x in pair], abs=1e-9)
    assert c["corp"]["miscalibration"] - c["corp"]["discrimination"] + c["corp"]["uncertainty"] == pytest.approx(want["brier"], abs=1e-9)
    assert c["rows"]["total"] == pytest.approx(14)  # the drawn weight 12 plus the two survivors
    lo, hi = c["brier"]["interval"]
    assert lo <= want["brier"] <= hi
    assert all(x["risk_interval"] is not None for x in c["discrimination"]["risk_coverage"][1:])


def test_the_brier_split_by_hand():
    # Four rows, weight 1: (0.1, wrong), (0.3, wrong), (0.7, right), (0.9, right). The fit is the outcome itself.
    # Brier 0.05 = (0.01 + 0.09 + 0.09 + 0.01) / 4. Fit scores 0, so miscalibration 0.05; the overall share 0.5 scores 0.25, so
    # discrimination 0.25; uncertainty 0.5 * 0.5 = 0.25. 0.05 - 0.25 + 0.25 = 0.05.
    s = reviews.brier_split(rows_of([(0.1, 0, 1), (0.3, 0, 1), (0.7, 1, 1), (0.9, 1, 1)]))
    assert (s["miscalibration"], s["discrimination"], s["uncertainty"], s["brier"]) == pytest.approx((0.05, 0.25, 0.25, 0.05))
    # Weighted, with a block of rows pooled: (0.2, right, 2), (0.4, wrong, 1), (0.6, right, 1), (0.8, right, 2). Total weight 6, share right 5/6.
    # The first two violate the order, so they pool to 2/3; the other two fit as 1. Brier (2 * 0.64 + 0.16 + 0.16 + 2 * 0.04) / 6 = 0.28.
    # The fit scores (2 * (1/3)^2 + (2/3)^2) / 6 = 1/9, so miscalibration 0.28 - 1/9 = 0.168889; the share 5/6 scores (5/6)(1/6) = 5/36,
    # so discrimination 5/36 - 1/9 = 1/36; uncertainty 5/36. 0.168889 - 0.027778 + 0.138889 = 0.28.
    rows = rows_of([(0.2, 1, 2), (0.4, 0, 1), (0.6, 1, 1), (0.8, 1, 2)])
    assert [(c, round(v, 6)) for c, v, _ in reviews.corp(rows)] == [(0.2, 0.666667), (0.4, 0.666667), (0.6, 1.0), (0.8, 1.0)]
    s = reviews.brier_split(rows)
    assert (s["miscalibration"], s["discrimination"], s["uncertainty"], s["brier"]) == pytest.approx((0.28 - 1 / 9, 1 / 36, 5 / 36, 0.28))


def test_the_weighted_calibration_with_two_bins_by_hand():
    # Rows (confidence, right, weight): (0.9, right, 1.2), (0.9, wrong, 1.0), (0.3, wrong, 2.0), (0.3, right, 0.5).
    # Bin 0.3: weight 2.5, share right 0.5 / 2.5 = 0.2, gap |0.2 - 0.3| = 0.1. Bin 0.9: weight 2.2, share 1.2 / 2.2 = 0.545455, gap 0.354545.
    # Calibration error (2.5 * 0.1 + 2.2 * 0.354545) / 4.7 = (0.25 + 0.78) / 4.7 = 0.219149. Unweighted it would be (2 * 0.1 + 2 * 0.4) / 4 = 0.25.
    bins, err = reviews.calibration_bins([(0.9, True, 1.2), (0.9, False, 1.0), (0.3, False, 2.0), (0.3, True, 0.5)])
    assert [(b.low, b.rows, b.share) for b in bins] == [(0.3, pytest.approx(2.5), pytest.approx(0.2)), (0.9, pytest.approx(2.2), pytest.approx(1.2 / 2.2))]
    assert err == pytest.approx(1.03 / 4.7)
    # Brier: (1.2 * 0.01 + 1.0 * 0.81 + 2.0 * 0.09 + 0.5 * 0.49) / 4.7 = (0.012 + 0.81 + 0.18 + 0.245) / 4.7 = 0.265106.
    assert reviews.brier(rows_of([(0.9, 1, 1.2), (0.9, 0, 1.0), (0.3, 0, 2.0), (0.3, 1, 0.5)])) == pytest.approx(1.247 / 4.7)


def test_the_calibration_error_is_read_beside_the_range_of_perfect_calibration():
    # One row at 0.5: every draw gives a gap of 0.5, so the range is a point.
    assert reviews.ece_range(rows_of([(0.5, 1, 1)])) == [0.5, 0.5]
    # 300 rows at 0.9 of which half are right: the error is 0.4, while confidences that are right 90 % of the time give a few points.
    rows = rows_of([(0.9, i % 2, 1) for i in range(300)])
    lo, hi = reviews.ece_range(rows)
    assert 0 <= lo < hi < 0.07
    assert reviews.calibration_bins([(r.c, r.num, r.w) for r in rows])[1] == pytest.approx(0.4)
    assert reviews.ece_equal_count(rows) == pytest.approx(0.4) and 0.4 > hi
    # A calibrated set reads inside its range, which is not a point.
    rng = random.Random(5)
    calibrated = rows_of([(c, rng.random() < c, 1) for c in (rng.choice([0.2, 0.5, 0.8]) for _ in range(300))])
    lo, hi = reviews.ece_range(calibrated)
    assert lo < reviews.ece_equal_count(calibrated) < hi + 0.02 and hi > lo


def test_the_calibration_error_uses_about_the_cube_root_of_n_equal_count_bins():
    # 8 rows: 8 ** (1/3) = 2 bins of 4 rows each, by confidence. Low bin (0.1, 0.2, 0.3, 0.4) right 0, 1, 0, 0: mean confidence 0.25,
    # share right 0.25, gap 0. High bin (0.6, 0.7, 0.8, 0.9) right 1, 1, 1, 0: mean 0.75, share 0.75, gap 0. So the error is 0,
    # where the ten fixed bins (each row alone in its bin) give the mean of |c - y|: (0.1 + 0.8 + 0.3 + 0.4 + 0.4 + 0.3 + 0.2 + 0.9) / 8 = 0.425.
    triples = [(0.1, 0, 1), (0.2, 1, 1), (0.3, 0, 1), (0.4, 0, 1), (0.6, 1, 1), (0.7, 1, 1), (0.8, 1, 1), (0.9, 0, 1)]
    rows = rows_of(triples)
    assert reviews.ece_equal_count(rows) == pytest.approx(0.0)
    assert reviews.calibration_bins([(r.c, r.num, r.w) for r in rows])[1] == pytest.approx(0.425)
    # Weighted: giving the wrong 0.9 row weight 3 moves the high bin to weight 6 with mean confidence (0.6 + 0.7 + 0.8 + 2.7) / 6 = 0.8,
    # share right 3 / 6 = 0.5, gap 0.3; the low bin is unchanged (weight 4, gap 0), so the error is 6 * 0.3 / 10 = 0.18.
    assert reviews.ece_equal_count(rows_of([*triples[:-1], (0.9, 0, 3)])) == pytest.approx(0.18)
    assert [reviews._ece_bin_count(n) for n in (1, 8, 27, 300)] == [1, 2, 3, 7]


def test_the_corp_curve_has_a_consistency_band_from_the_same_draws():
    # 200 rows at 0.5 half right: the fit is the flat 0.5, and under perfect calibration the share right of 200 fair draws sits
    # in 0.5 +- 1.96 * 0.0354 = [0.43, 0.57] (the pooled fit at one confidence is the mean outcome).
    rows = rows_of([(0.5, i % 2, 1) for i in range(200)])
    [b] = reviews.calibration_statistics(rows)["corp"]["band"]
    assert b["confidence"] == 0.5 and 0.42 < b["low"] < 0.46 and 0.54 < b["high"] < 0.58
    # The band comes from the draws that give the ECE range: same seed, same ranges on a second call.
    assert reviews.calibration_draws(rows) == reviews.calibration_draws(rows)
    # The observed curve at a confidence is not in the band when the outcomes are far from it: 0.9 right half the time.
    far = rows_of([(0.9, i % 2, 1) for i in range(200)])
    assert reviews.calibration_statistics(far)["corp"]["band"][0]["low"] > 0.8


def test_discrimination_by_hand():
    # Confidences 0.9 (right), 0.8 (wrong), 0.7 (right), 0.6 (wrong), weight 1. Pairs (right, wrong): 4, ordered correctly: 3, so AUROC 0.75.
    # Average precision: precision at each right row, 1 / 1 and 2 / 3, each worth recall 1/2: (1 + 2/3) / 2 = 0.833333.
    rows = rows_of([(0.9, 1, 1), (0.8, 0, 1), (0.7, 1, 1), (0.6, 0, 1)])
    assert reviews.auroc(rows) == pytest.approx(0.75) and reviews.average_precision(rows) == pytest.approx(5 / 6)
    # Risk and coverage: accepting at 0.9 covers 1/4 with risk 0; at 0.8, 1/2 with 1/2; at 0.7, 3/4 with 1/3; at 0.6, all with 1/2.
    assert [x for t in reviews.risk_coverage(rows) for x in t] == pytest.approx([0.9, 0.25, 0.0, 0.8, 0.5, 0.5, 0.7, 0.75, 1 / 3, 0.6, 1.0, 0.5])
    # One class only has no ROC area.
    assert reviews.auroc(rows_of([(0.9, 1, 1), (0.5, 1, 1)])) is None


def test_the_interval_of_a_statistic_covers_the_value_and_is_not_a_point():
    rows = rows_of(random_triples(4, 80))
    st = reviews.calibration_statistics(rows)
    for m in (st["brier"], st["discrimination"]["auroc"], st["discrimination"]["average_precision"]):
        assert m["interval"][0] < m["value"] < m["interval"][1]


# --- agreement ---

def counts_of(a, b):
    """(neither, only the second, only the first, both) from two lists of booleans."""
    c = [0, 0, 0, 0]
    for x, y in zip(a, b):
        c[x * 2 + y] += 1
    return c


def library_alpha_of(a, b):
    return float(library_alpha(reliability_data=[[int(x) for x in a], [int(y) for y in b]], level_of_measurement="nominal"))


def test_gwet_and_krippendorff_by_hand():
    # Eight cells: both raised 1, only the first 1, only the second 1, neither 5. Observed agreement 6/8; each layer raised 2/8, so the mean
    # share raised is 0.25 and chance agreement is 2 * 0.25 * 0.75 = 0.375. AC1 = (0.75 - 0.375) / (1 - 0.375) = 0.6 (kappa is 1/3 here).
    # Alpha: 2 cells differ; the coincidence counts are 12 of "not raised" and 4 of "raised": 1 - 2 * (2 * 8 - 1) / (12 * 4) = 0.375.
    counts = (5, 1, 1, 1)
    assert reviews.gwet_ac1(counts) == pytest.approx(0.6)
    assert reviews.krippendorff_alpha(counts) == pytest.approx(0.375)
    assert library_alpha_of([1, 1, 0, 0, 0, 0, 0, 0], [1, 0, 1, 0, 0, 0, 0, 0]) == pytest.approx(0.375)
    assert reviews.krippendorff_alpha((4, 0, 0, 0)) is None


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_alpha_equals_the_library_on_a_seeded_random_set(seed):
    rng = random.Random(seed)
    a = [rng.random() < 0.3 for _ in range(80)]
    b = [x if rng.random() < 0.6 else rng.random() < 0.3 for x in a]
    assert reviews.krippendorff_alpha(counts_of(a, b)) == pytest.approx(library_alpha_of(a, b), abs=1e-9)
    # AC1 by the formula in Gwet's paper, from the two lists rather than from the counts.
    n, po = len(a), sum(x == y for x, y in zip(a, b)) / len(a)
    pi = (sum(a) / n + sum(b) / n) / 2
    assert reviews.gwet_ac1(counts_of(a, b)) == pytest.approx((po - 2 * pi * (1 - pi)) / (1 - 2 * pi * (1 - pi)), abs=1e-9)


def test_the_report_gives_ac1_and_alpha_beside_the_share_and_kappa(tmp_path):
    folder = fresh(tmp_path, [("r1", "checks", {}), ("r2", "reviewer", {"covers": ["cat-1"]})])
    for fid, item, cat, rv in (("a1", "item-a", "cat-1", "r1"), ("a2", "item-b", "cat-1", "r1"), ("a3", "item-d", "cat-2", "r1"),
                               ("b1", "item-a", "cat-1", "r2"), ("b2", "item-c", "cat-1", "r2")):
        finding(folder, fid, item, cat, review=rv)
    [a] = reviews.report(folder)["agreement"]
    # The cells are those of the test above: 8 cells, both 1, only checks 1, only reviewer 1, neither 5.
    assert a["statistics"]["ac1"] == pytest.approx(0.6) and a["statistics"]["krippendorff_alpha"] == pytest.approx(0.375)
    assert a["kappa"] == pytest.approx(1 / 3)


def test_the_pair_table_by_hand():
    # Weights 1, 1, 1.2, 1, 2: units caught (first, second) as (yes, yes), (yes, no), (no, yes), (no, no), (no, no).
    rows = [("u1", 1, True, True), ("u2", 1, True, False), ("u3", 1.2, False, True), ("u4", 1, False, False), ("u5", 2, False, False)]
    t = reviews.pair_table(rows)
    # The first missed 4.2 of 6.2, the second 4 of 6.2; independent layers would miss both on 4.2 * 4 / 6.2 = 2.709677; they did on 3.
    assert [t[k]["total"] for k in ("caught_by_both", "caught_by_first_only", "caught_by_second_only", "missed_by_both")] == pytest.approx([1, 1, 1.2, 3])
    assert t["expected_joint_misses"] == pytest.approx(4.2 * 4 / 6.2)
    assert t["observed_over_expected"] == pytest.approx(3 / (4.2 * 4 / 6.2))


def test_joint_misses_read_near_one_for_independent_layers_and_above_one_for_layers_that_miss_the_same_items():
    rng = random.Random(11)
    items = range(2000)
    # Layer one misses 10 % and layer two 50 %. Pooled rates would expect 0.3 * 0.3 = 9 % joint misses where independent layers give 5 %.
    independent = [(f"i{i}", 1.0, rng.random() > 0.1, rng.random() > 0.5) for i in items]
    assert 0.85 < reviews.pair_table(independent)["observed_over_expected"] < 1.15
    # The second layer misses what the first misses, and a tenth more.
    shared = []
    for i in items:
        first = rng.random() > 0.1
        shared.append((f"i{i}", 1.0, first, first and rng.random() > 0.4))
    assert reviews.pair_table(shared)["observed_over_expected"] > 1.5


def test_the_report_tables_catches_and_misses_per_pair_over_known_units(tmp_path):
    folder = fresh(tmp_path, [("r1", "checks", {}), ("r2", "reviewer", {"covers": ["cat-1"]}), ("r3", "final", {})])
    for fid, item, rv in (("a1", "item-a", "r1"), ("a2", "item-b", "r1"), ("a3", "item-c", "r1"), ("b1", "item-c", "r2"), ("b2", "item-d", "r2")):
        finding(folder, fid, item, review=rv)
    finding(folder, "a4", "item-f", "cat-2", review="r1")  # a defect in a category the reviewer does not cover: not in the table
    judgment(folder, "m1", "r3", "b1", "merge", into="a3")
    for n, fid in enumerate(("a1", "a2", "a3", "b2", "a4")):
        verdict(folder, f"v{n}", fid, "defect")
    reviews.append(folder, {"kind": "defect", "id": "e1", "subject": "subj", "item": "item-e", "category": "cat-1", "location": "x",
                            "found_by": "owner", "seen_by": ["r1", "r2"]})
    stats = {tuple(a["layers"]): a["statistics"]["known_units"] for a in reviews.report(folder)["agreement"]}
    # Known units: a1 and a2 raised by checks only, a3 (merged with b1) by both, b2 by reviewer only, e1 by no layer. All five were looked at
    # by both layers (a4 only by checks, so it is left out). Checks missed b2 and e1 (2); reviewer missed a1, a2 and e1 (3); both missed e1 (1); independent layers would give 2 * 3 / 5 = 1.2.
    t = stats[("checks", "reviewer")]
    assert [len(t[k]["ids"]) for k in ("caught_by_both", "caught_by_first_only", "caught_by_second_only", "missed_by_both")] == [1, 2, 1, 1]
    assert t["expected_joint_misses"] == pytest.approx(1.2) and t["observed_over_expected"] == pytest.approx(1 / 1.2)
    assert [i for i, _ in t["missed_by_both"]["ids"]] == ["e1"]


# --- seeds, the full split ---

def test_the_owners_accuracy_on_seeds_is_split_by_whether_the_layers_were_right_wrong_or_silent(tmp_path):
    scope = [*ITEMS, "item-s", "item-t", "item-u", "item-v"]
    folder = fresh(tmp_path, [("r1", "checks", {"scope": scope}), ("r2", "reviewer", {"scope": scope})], seeds=True)
    seeds = tmp_path / "seeds"
    for sid, item, kind in (("k1", "item-s", "defect"), ("k2", "item-t", "defect"), ("k3", "item-u", "clean"),
                            ("k4", "item-v", "false_flag"), ("k5", "item-w", "defect")):
        reviews.append(seeds, {"kind": "seed", "id": sid, "wave": "w1", "item": item, "seed_kind": kind, "category": "cat-1", "location": "x",
                               "size_class": "small", "files": [{"path": "a.txt", "before_sha256": "0" * 64, "after_sha256": "1" * 64}]})
    finding(folder, "fs", "item-s", "cat-1", location="x")   # checks raises the defect seed s
    finding(folder, "fu", "item-u", "cat-2", location="y")   # and flags the clean control u, on another category
    for n, (item, call) in enumerate((("item-s", "defect"), ("item-t", "fine"), ("item-u", "fine"), ("item-v", "defect"), ("item-w", "defect"))):
        reviews.append(folder, {"kind": "verdict", "id": f"iv{n}", "item": item, "call": call, "basis": "objective", "flags_shown": False,
                                "picked_at": "2026-12-01T10:00:00Z"})
    figs = {f["layers"]: f for f in reviews.report(folder, seeds_dir=seeds)["flags_shown"]["owner_accuracy_on_seeds_by_layers"]}
    # Right: s (a layer raised the defect; owner right) and v (the false flag was left alone; owner called it a defect, wrong): 1 of 2.
    # Wrong: t (no layer raised the defect; owner called it fine, wrong) and u (a layer flagged the clean control; owner right): 1 of 2.
    # Silent: w, which no pass had in scope; the owner called the defect: 1 of 1.
    got = {k: (f["numerator"]["total"], f["denominator"]["total"]) for k, f in figs.items()}
    assert got == {"layers right": (1, 2), "layers wrong": (1, 2), "no layer covered it": (1, 1)}
    assert sorted(i for i, _ in figs["layers wrong"]["denominator"]["ids"]) == ["k2", "k3"]


# --- the bootstrap's coverage ---

def test_the_bootstrap_interval_covers_the_true_share_at_about_the_stated_rate(monkeypatch):
    # 300 sets of 40 rows from a true share of 0.3, 200 draws each, about 1.5 s. Over 8 seeds of the sets the coverage was
    # 0.960, 0.930, 0.943, 0.963, 0.957, 0.963, 0.947, 0.943 (mean 0.951, spread 0.93 to 0.963; the binomial spread of 300 sets is 0.013).
    # The accepted range is 0.90 to 0.99: four spreads below the stated 0.95, and a percentile bootstrap at n = 40 may run a little low.
    monkeypatch.setattr(reviews, "BOOTSTRAP_DRAWS", 200)
    rng, hit, sets = random.Random(3), 0, 300
    for _ in range(sets):
        rows = [Row(f"r{i}", rng.random() < 0.3, 1.0, "all", f"r{i}") for i in range(40)]
        lo, hi = reviews._bootstrap(rows)
        hit += lo <= 0.3 <= hi
    assert 0.90 <= hit / sets <= 0.99


def test_kappa_by_hand_and_the_agreement_statistics_from_item_sums():
    # Counts (neither, only second, only first, both) = (5, 1, 1, 1): n = 8, raised shares 2/8 each, po = 6/8, pe = 0.75 * 0.75 + 0.25 * 0.25 = 0.625,
    # kappa (0.75 - 0.625) / (1 - 0.625) = 1/3.
    assert reviews.cohen_kappa((5, 1, 1, 1)) == pytest.approx(1 / 3) and reviews.cohen_kappa((0, 0, 0, 0)) is None
    # Two items with the six sums (neither, only second, only first, both, keys both raised, keys either raised):
    # A = (4, 1, 1, 2, 1, 2) and B = (2, 0, 1, 1, 1, 1) add to (6, 1, 2, 3, 2, 3): n = 12, share both 2/3, first raised 5/12, second 4/12,
    # po = 9/12, pe = 7/12 * 8/12 + 5/12 * 4/12 = 19/36, kappa (27 - 19) / (36 - 19) = 8/17.
    items = [Row("A", (4, 1, 1, 2, 1, 2), 1, "c", "A"), Row("B", (2, 0, 1, 1, 1, 1), 1, "c", "B")]
    got = reviews._agreement_statistics(items)
    assert got[:4] == pytest.approx([2 / 3, 5 / 12, 1 / 3, 8 / 17])
    assert got[4] == pytest.approx(reviews.gwet_ac1((6, 1, 2, 3))) and got[5] == pytest.approx(reviews.krippendorff_alpha((6, 1, 2, 3)))


def test_the_agreement_statistics_come_with_intervals_that_hold_the_value(tmp_path):
    folder = fresh(tmp_path, [("r1", "checks", {}), ("r2", "reviewer", {})])
    for n, item in enumerate(ITEMS):
        finding(folder, f"a{n}", item, "cat-1", review="r1")
        if n % 2 == 0:
            finding(folder, f"b{n}", item, "cat-1", review="r2")
    [a] = reviews.report(folder)["agreement"]
    iv = a["statistics"]["intervals"]
    assert set(iv) == {"share_both_raised", "raised_share_first", "raised_share_second", "kappa", "ac1", "krippendorff_alpha"}
    assert iv["share_both_raised"][0] <= a["shared"]["total"] / a["raised_by_either"]["total"] <= iv["share_both_raised"][1]
    assert all(v is None or v[0] <= v[1] for v in iv.values())


def test_a_layers_marginal_catches_are_its_alone_defects_and_alone_false_flags(tmp_path):
    folder = fresh(tmp_path, [("r1", "checks", {}), ("r2", "reviewer", {})])
    # u1: only checks raised it, a defect. u2: both raised it (r2's finding is merged into r1's), a defect: nobody's alone.
    # u3: only reviewer raised it, called fine: one added false flag for reviewer. u4: only checks, fine: one for checks.
    # u5: both raised it, fine: nobody's alone, so it adds no false flag to either.
    for fid, item, rv in (("u1", "item-a", "r1"), ("u2", "item-b", "r1"), ("u2b", "item-b", "r2"), ("u3", "item-c", "r2"),
                          ("u4", "item-d", "r1"), ("u5", "item-e", "r1"), ("u5b", "item-e", "r2")):
        finding(folder, fid, item, "cat-1", review=rv, location=fid)
    judgment(folder, "m1", "r2", "u2b", "merge", into="u2")
    judgment(folder, "m2", "r2", "u5b", "merge", into="u5")
    for n, (fid, call) in enumerate((("u1", "defect"), ("u2", "defect"), ("u3", "fine"), ("u4", "fine"), ("u5", "fine"))):
        verdict(folder, f"v{n}", fid, call)
    lay = reviews.report(folder)["layers"]
    assert (lay["checks"]["statistics"]["only_this_layer_caught"]["total"], lay["checks"]["statistics"]["added_false_flags"]["total"]) == (1, 1)
    assert (lay["reviewer"]["statistics"]["only_this_layer_caught"]["total"], lay["reviewer"]["statistics"]["added_false_flags"]["total"]) == (0, 1)
    assert [i for i, _ in lay["checks"]["statistics"]["only_this_layer_caught"]["ids"]] == ["u1"]
    assert [i for i, _ in lay["reviewer"]["statistics"]["added_false_flags"]["ids"]] == ["u3"]


def test_the_miss_rate_by_fifth_of_confidence_and_whether_it_falls_steadily():
    # Ten drops at 0.1 .. 1.0, the owner called these defects (the drop was wrong): 0.1, 0.2, 0.3, 0.5. Fifths hold two each:
    # (0.1, 0.2) 2 of 2, (0.3, 0.4) 1 of 2, (0.5, 0.6) 1 of 2, (0.7, 0.8) 0 of 2, (0.9, 1.0) 0 of 2: 1, 1/2, 1/2, 0, 0, which never rises.
    right = {0.1: 0, 0.2: 0, 0.3: 0, 0.4: 1, 0.5: 0, 0.6: 1, 0.7: 1, 0.8: 1, 0.9: 1, 1.0: 1}
    m = reviews.miss_by_fifth(rows_of([(c, y, 1) for c, y in right.items()]))
    assert [f["value"] for f in m["fifths"]] == [1.0, 0.5, 0.5, 0.0, 0.0] and m["falls_steadily"] is True
    assert [f["confidence"] for f in m["fifths"]][1] == [0.3, 0.4] and m["fifths"][1]["method"] == "Wilson"
    # Swap two calls so the second fifth is worse than the first: 0.1 and 0.2 right, 0.3 and 0.4 wrong: 0, 1, ... rises.
    bumpy = {**right, 0.1: 1, 0.2: 1, 0.4: 0}
    assert reviews.miss_by_fifth(rows_of([(c, y, 1) for c, y in bumpy.items()]))["falls_steadily"] is False
    # Weighted rows get the bootstrap interval, and fewer than five rows get fewer fifths.
    assert reviews.miss_by_fifth(rows_of([(c, y, 1.2) for c, y in right.items()]))["fifths"][0]["method"].startswith("stratified cluster")
    assert len(reviews.miss_by_fifth(rows_of([(0.5, 1, 1), (0.6, 0, 1)]))["fifths"]) == 2


def test_the_cutoff_is_the_last_one_before_the_first_whose_bound_is_above_the_target():
    steps = [(0.9, 0.01), (0.8, 0.03), (0.7, 0.08), (0.6, 0.02)]
    # Strictest down: 0.9 passes, 0.8 passes, 0.7 fails at 0.08, so the answer is 0.8, though 0.6 would pass again: the sequence stops
    # at the first failure. The cutoff with the lowest bound (0.9) is a different answer.
    assert reviews.choose_cutoff(steps, 0.05) == 0.8
    assert reviews.choose_cutoff([(0.9, 0.2), (0.8, 0.01)], 0.05) is None
    assert reviews.choose_cutoff([(0.95, None), (0.9, 0.01), (0.5, 0.04)], 0.05) == 0.5  # a cutoff that accepts nothing has no bound
    assert reviews.choose_cutoff([(0.9, 0.05)], 0.05) == 0.9  # a bound equal to the target passes


def test_the_report_chooses_a_cutoff_only_when_a_target_is_given(tmp_path):
    folder = fresh(tmp_path, [("r2", "reviewer", {})])
    for n in range(29):
        finding(folder, f"f{n}", "item-a", "cat-1", review="r2", location=f"l{n}", confidence=0.9, confidence_kind="stated")
        verdict(folder, f"v{n}", f"f{n}", "defect")
    assert reviews.report(folder, cutoffs=(0.5, 0.9, 0.95))["cutoff_choice"] == []
    # 0 of 29 fine at 0.9 and at 0.5: bound 0.0981. A target of 0.1 passes both, so the lowest cutoff stands; 0.95 accepts nothing.
    [c] = reviews.report(folder, cutoffs=(0.5, 0.9, 0.95), miss_target=0.1)["cutoff_choice"]
    assert (c["layer"], c["cutoff"]) == ("reviewer", 0.5) and [t["cutoff"] for t in c["tested"]] == [0.9, 0.5]
    # A target of 0.05 fails at the first tested cutoff, so none is chosen. At alpha 0.2 the bound is 1 - 0.2 ** (1 / 29) = 0.054: still none at 0.05.
    assert reviews.report(folder, cutoffs=(0.5, 0.9), miss_target=0.05)["cutoff_choice"][0]["cutoff"] is None
    assert reviews.report(folder, cutoffs=(0.5, 0.9), miss_target=0.06, alpha=0.2)["cutoff_choice"][0]["cutoff"] == 0.5
    [w] = [w for w in reviews.report(folder, cutoffs=(0.9,), alpha=0.2)["work_saved"]]
    assert w["miss_rate_upper_bound"] == pytest.approx(1 - 0.2 ** (1 / 29), abs=1e-9)  # 0.05399
    with pytest.raises(reviews.ReviewsError):
        reviews.report(folder, miss_target=1.5)


def test_the_owners_agreement_with_their_own_repeats_comes_with_the_repeat_count(tmp_path):
    folder, _ = weighted(tmp_path)
    verdict(folder, "vr1", "s1", "defect", repeat_of="vs1")  # repeats a defect call and agrees
    verdict(folder, "vr2", "s2", "defect", repeat_of="vs2")  # first called fine, now defect: disagrees
    verdict(folder, "vr3", "s2", "unsure", repeat_of="vs2")  # an unsure repeat is no call to agree or disagree with
    oa = reviews.report(folder)["owner_agreement"]["all"]
    # Counts (first called, second called): (defect, defect) and (fine, defect): half agree; kappa is 0 as the second call is always defect.
    assert oa["repeats"]["total"] == 2 and oa["agreement"]["value"] == 0.5 and oa["kappa"] == pytest.approx(0.0)
    assert "2 repeats" in oa["note"] and "30" in oa["note"]
    # The repeats are not counted among the main verdicts: the figures that held before still hold.
    assert reviews.report(folder)["layers"]["reviewer"]["precision"]["denominator"]["total"] == pytest.approx(14)
    # With no repeats the count is zero and the agreement is empty.
    none = reviews.report(weighted(tmp_path / "x")[0])["owner_agreement"]["all"]
    assert none["repeats"]["total"] == 0 and none["agreement"]["value"] is None


def test_the_calibration_report_uses_equal_count_error_and_keeps_the_ten_bins_as_counts():
    # The 8-row set of the cube-root test: equal-count error 0, ten fixed bins 0.425 (see there).
    rows = rows_of([(0.1, 0, 1), (0.2, 1, 1), (0.3, 0, 1), (0.4, 0, 1), (0.6, 1, 1), (0.7, 1, 1), (0.8, 1, 1), (0.9, 0, 1)])
    ece = reviews.calibration_statistics(rows)["ece"]
    assert (ece["value"], ece["bins"]) == (pytest.approx(0.0), 2)
    assert "equal-count" in ece["range_method"]
