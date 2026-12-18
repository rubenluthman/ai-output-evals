"""Tests for ``reviews report``. Every expected value is worked out by hand in the comment above its assertion.

The weighted scenario (``weighted``): layer "reviewer" raises 14 findings in cat-1 at confidence 0.9: s1 and s2 (kept by the
layer "final") and d1 to d12 (dropped by "final"). An audit of the dropped population with rate 0.25 and minimum 10 draws 10 of
the 12, so each drawn drop stands for 12 / 10 = 1.2 rows. The owner calls s1 a defect, s2 fine, the first three drawn drops
defects and the last seven fine. The two undrawn drops have no weight.
"""

import json
import math
import os
import subprocess

import pytest
from test_reviews_support import ITEMS, build, finding, judgment, review_record, round_one, seeds_folder, setup_record, wave_record

from ai_output_evals import picks, reviews
from ai_output_evals.cli import main


def verdict(folder, vid, fid, call, basis="objective", flags_shown=False, picked_at="2026-12-01T10:00:00Z", **extra):
    rec = {"kind": "verdict", "id": vid, "finding": fid, "call": call, "flags_shown": flags_shown, "picked_at": picked_at, **extra}
    if call != "unsure":
        rec["basis"] = basis
    return reviews.append(folder, rec)


def audit(folder, of="dropped", rate=1.0, minimum=0, seed=1):
    return reviews.sample(folder, "subj", of, rate, minimum, seed, rnd=1)[0]


def fresh(tmp_path, specs, **setup_extra):
    """A folder with the setup, the wave and the reviews given as (id, layer, extra fields)."""
    folder = tmp_path / "data"
    reviews.append(folder, setup_record(tmp_path, **setup_extra))
    reviews.append(folder, wave_record())
    for rid, layer, extra in specs:
        reviews.append(folder, review_record(rid, layer, **extra))
    return folder


def weighted(tmp_path, conf=None):
    folder = build(tmp_path)
    ids = ["s1", "s2"] + [f"d{i}" for i in range(1, 13)]
    for fid in ids:
        item = "item-a" if fid[0] == "s" else "item-b"
        finding(folder, fid, item, "cat-1", review="r2", location=fid,
                confidence=(conf or {}).get(fid, 0.9), confidence_kind="stated")
    for n, fid in enumerate(ids):
        judgment(folder, f"j{n}", "r3", fid, "keep" if fid[0] == "s" else "drop")
    drawn = audit(folder, rate=0.25, minimum=10)["drawn"]
    verdict(folder, "vs1", "s1", "defect")
    verdict(folder, "vs2", "s2", "fine")
    for n, fid in enumerate(drawn):
        verdict(folder, f"vd{n}", fid, "defect" if n < 3 else "fine")
    return folder, drawn


def walk(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from walk(v)


def ids_of(t):
    return [i for i, _ in t["ids"]]


def test_a_drawn_drop_weighs_the_population_over_the_draw_and_the_figures_carry_it(tmp_path):
    folder, drawn = weighted(tmp_path)
    assert len(drawn) == 10
    rep = reviews.report(folder)
    # Precision of what the reviewer raised: defects 1 (s1) + 3 * 1.2 = 4.6 of 2 + 10 * 1.2 = 14; 1 / 0.25 = 4 would give 13 of 42.
    p = rep["layers"]["reviewer"]["precision"]
    assert p["numerator"]["total"] == pytest.approx(4.6)
    assert p["denominator"]["total"] == pytest.approx(14)
    assert p["value"] == pytest.approx(4.6 / 14)
    assert [w for i, w in p["denominator"]["ids"] if i in drawn] == [pytest.approx(1.2)] * 10
    # What "final" dropped and the owner called fine: 7 * 1.2 = 8.4 of 12, so 0.7.
    d = rep["layers"]["final"]["drop_precision"]
    assert (d["numerator"]["total"], d["denominator"]["total"], d["value"]) == (pytest.approx(8.4), pytest.approx(12), pytest.approx(0.7))
    assert d["method"].startswith("stratified cluster bootstrap")
    # What "final" kept and the owner called a defect: s1 of s1 and s2, both weight 1, so 1 of 2 by Wilson.
    k = rep["layers"]["final"]["keep_precision"]
    assert (k["numerator"]["total"], k["denominator"]["total"], k["method"]) == (1, 2, "Wilson")
    # The two drops outside the draw carry no weight and sit in no figure.
    assert rep["layers"]["reviewer"]["undrawn"]["total"] == 2


def test_in_the_json_every_number_equals_the_sum_of_its_id_and_weight_pairs(tmp_path):
    folder, _ = weighted(tmp_path)
    path = tmp_path / "report.json"
    reviews.write_json(reviews.report(folder), path)
    rep = json.loads(path.read_text())
    assert rep["schema"] == "ai-output-evals-review-report-1"
    counted = [x for x in walk(rep) if set(x) == {"total", "ids"}]
    assert len(counted) > 40
    for x in counted:
        assert x["total"] == pytest.approx(math.fsum(w for _, w in x["ids"]))
    # 12 * 1.2 is not a count of ids: a total that counts pairs instead of adding weights is caught here.
    assert any(x["total"] == pytest.approx(12) and len(x["ids"]) == 10 for x in counted)


def test_the_weighted_calibration_differs_from_the_row_counts_by_the_hand_value(tmp_path):
    folder, _ = weighted(tmp_path)
    rep = reviews.report(folder)
    c = next(x for x in rep["calibration"] if (x["layer"], x["confidence_kind"], x["of"]) == ("reviewer", "stated", "findings"))
    # One bin, 0.9. Defects: 1 + 3 * 1.2 = 4.6 of 14, so share 0.32857 (by rows it would be 4 of 12 = 0.33333) and error 0.57143 (0.56667).
    [b] = c["bins"]
    assert (b["low"], b["confidence"], b["weight"]["total"]) == (0.9, pytest.approx(0.9), pytest.approx(14))
    assert b["share"] == pytest.approx(4.6 / 14)
    assert c["error"] == pytest.approx(0.9 - 4.6 / 14)
    assert c["error"] != pytest.approx(0.9 - 4 / 12, abs=1e-4)
    # The layer "final" calls a drop at 0.8: right where the owner called it fine, 8.4 of 12.
    f = next(x for x in rep["calibration"] if (x["layer"], x["of"]) == ("final", "drop"))
    assert f["bins"][0]["share"] == pytest.approx(0.7) and f["error"] == pytest.approx(0.1)


def test_calibration_on_weight_one_rows_is_the_row_count_calibration_of_picks():
    # Hand: bin 0.9 holds two rows at 0.9, one right: share 0.5, error 0.4 over 2 rows; bin 0.1 holds one row at 0.15, right: error 0.85.
    bins, err = picks.calibration_bins([(0.9, True, 1), (0.9, False, 1), (0.15, True, 1)])
    assert [(b.low, b.rows, b.confidence, b.share) for b in bins] == [(0.1, 1, 0.15, 1.0), (0.9, 2, 0.9, 0.5)]
    assert err == pytest.approx((1 * 0.85 + 2 * 0.4) / 3) == pytest.approx(picks.calibration_error(bins))
    # A weight of 1.2 on the right row: share 1.2 / 2.2, so the bin's error is 0.9 - 0.54545 = 0.35455 and the rows add to 2.2.
    [b], err = picks.calibration_bins([(0.9, True, 1.2), (0.9, False, 1.0)])
    assert (b.rows, b.share, err) == (pytest.approx(2.2), pytest.approx(1.2 / 2.2), pytest.approx(0.9 - 1.2 / 2.2))


def test_a_drop_at_0_9_that_the_owner_called_fine_is_right_in_the_0_9_bin(tmp_path):
    folder = round_one(tmp_path)
    finding(folder, "f7", "item-g", "cat-1")
    reviews.append(folder, {"kind": "judgment", "id": "j8", "review": "r2", "finding": "f7", "call": "drop", "reason": "because",
                            "confidence": 0.9, "confidence_kind": "stated"})
    audit(folder)
    verdict(folder, "v1", "f7", "fine")
    c = next(x for x in reviews.report(folder)["calibration"] if (x["layer"], x["of"]) == ("reviewer", "drop"))
    # Only f7 has a verdict: one row at 0.9, right because the owner agreed it is fine, so share 1 and error 0.1.
    [b] = c["bins"]
    assert (b["low"], b["share"], b["weight"]["total"], c["error"]) == (0.9, 1.0, 1, pytest.approx(0.1))


def test_a_merged_finding_takes_its_targets_verdict_and_weight_and_two_merged_findings_are_one_defect(tmp_path):
    folder = round_one(tmp_path)
    verdict(folder, "v1", "f1", "defect")
    rep = reviews.report(folder)
    # f6 is merged into f1, so f1 and f6 both read "defect" at weight 1, but they are one unit: recall counts f1 once.
    assert ids_of(rep["layers"]["checks"]["precision"]["denominator"]) == ["f1", "f6"]
    assert ids_of(rep["layers"]["checks"]["precision"]["numerator"]) == ["f1", "f6"]
    assert rep["layers"]["checks"]["recall"]["denominator"]["ids"] == [["f1", 1.0]]


def test_non_judgeable_categories_show_counts_and_no_precision(tmp_path):
    folder = round_one(tmp_path)
    verdict(folder, "v1", "f1", "fine")
    verdict(folder, "v4", "f4", "defect")  # f4 is in cat-3, which the owner cannot judge
    lay = reviews.report(folder)["layers"]["checks"]
    assert lay["by_category"]["cat-3"]["ids"] == [["f4", 1]]
    assert lay["non_judgeable"] == ["cat-3"]
    # Precision rows are f1 and f6 (fine, fine): 0 of 2. A defect verdict on f4 would make it 1 of 3.
    assert (lay["precision"]["numerator"]["total"], lay["precision"]["denominator"]["total"]) == (0, 2)


def test_unsure_counts_in_neither_term_of_precision(tmp_path):
    folder = round_one(tmp_path)
    verdict(folder, "v1", "f1", "unsure")
    lay = reviews.report(folder)["layers"]["checks"]
    # f1 and f6 (merged into f1) are unsure; every other judgeable finding has no verdict or no weight yet.
    assert lay["precision"]["rows"] == 0
    assert ids_of(lay["unsure"]) == ["f1", "f6"]


def test_a_blind_verdict_shown_with_flags_enters_no_main_figure(tmp_path):
    folder = round_one(tmp_path)
    verdict(folder, "v1", "f1", "defect", flags_shown=True)
    rep = reviews.report(folder)
    assert rep["layers"]["checks"]["precision"]["rows"] == 0
    assert ids_of(rep["flags_shown"]["flags_shown_verdicts"]) == ["v1"]


def test_an_escape_matching_an_undrawn_drop_stays_out_of_the_weighted_recall(tmp_path):
    folder, drawn = weighted(tmp_path)
    audit_rec = next(a for a in reviews.load_state(folder).live("audit"))
    undrawn = [f for f in audit_rec["population"] if f not in drawn]
    base = {"kind": "defect", "subject": "subj", "item": "item-b", "category": "cat-1", "found_by": "owner", "introduced_in": "c1"}
    reviews.append(folder, {**base, "id": "e1", "location": "d-undrawn", "matches": undrawn[0]})
    reviews.append(folder, {**base, "id": "e2", "location": "nobody", "item": "item-c"})
    rep = reviews.report(folder)
    esc = {e["id"]: e for e in rep["escapes"]}
    assert (esc["e1"]["kind"], esc["e1"]["counted_in_weighted_figures"]) == ("raised, then dropped and not drawn", False)
    assert (esc["e2"]["kind"], esc["e2"]["counted_in_weighted_figures"]) == ("raised by no layer", True)
    # Known units the reviewer looked at: s1 (1) and three drawn defects (3 * 1.2) = 4.6, plus e2 (1) = 5.6. e1 would make 6.6.
    assert rep["layers"]["reviewer"]["recall"]["denominator"]["total"] == pytest.approx(5.6)
    assert "e1" not in ids_of(rep["layers"]["reviewer"]["recall"]["denominator"])


def test_a_pass_that_did_not_cover_the_category_is_not_charged_a_miss(tmp_path):
    folder = fresh(tmp_path, [("r1", "checks", {}), ("r2", "reviewer", {"covers": ["cat-1"]})])
    reviews.append(folder, {"kind": "defect", "id": "e1", "subject": "subj", "item": "item-a", "category": "cat-2", "location": "x",
                            "found_by": "owner", "introduced_in": "c1"})
    lay = reviews.report(folder)["layers"]
    # r1 covers cat-2 and missed it: 0 of 1. r2 covers only cat-1, so no row at all.
    assert (lay["checks"]["recall"]["rows"], lay["checks"]["recall"]["numerator"]["total"]) == (1, 0)
    assert lay["reviewer"]["recall"]["rows"] == 0


def test_a_pass_on_an_uncommitted_tree_is_not_charged_for_a_defect_fixed_in_that_tree(tmp_path):
    folder = fresh(tmp_path, [("r1", "checks", {}), ("r2", "reviewer", {}), ("r3", "final", {}),
                              ("r4", "final", {"commit": None, "base_commit": "c1", "tree": "t1"})])
    reviews.append(folder, {"kind": "defect", "id": "e1", "subject": "subj", "item": "item-a", "category": "cat-1", "location": "x",
                            "found_by": "owner", "introduced_in": "c1", "fixed_in": "t1"})
    esc = reviews.report(folder)["escapes"]
    # The three committed passes (commit c1, where the defect was) looked; r4 reviewed a tree that has the fix and is not charged.
    assert [e["passes"] for e in esc] == [["r1", "r2", "r3"]]


def test_a_defect_settled_for_later_is_charged_once_to_the_passes_before_the_verdict(tmp_path):
    day = lambda d: f"2026-12-{d:02d}T10:00:00Z"  # noqa: E731
    folder = fresh(tmp_path, [("r1", "checks", {"at": day(1)}), ("r2", "reviewer", {"at": day(2)}), ("r5", "final", {"at": day(10)})])
    finding(folder, "f1", "item-a", "cat-1", review="r1")
    verdict(folder, "v1", "f1", "defect", action="roadmap", at=day(5))
    lay = reviews.report(folder)["layers"]
    # r1 raised it (1 of 1), r2 ran before the verdict and missed it (0 of 1), r5 ran after: not charged, no row.
    assert [(lay[n]["recall"]["rows"], lay[n]["recall"]["numerator"]["total"]) for n in ("checks", "reviewer", "final")] == [(1, 1), (1, 0), (0, 0)]


def test_intervals_by_hand():
    lo, hi = reviews.wilson(3, 4)
    # Centre (0.75 + 0.48020) / 1.96040 = 0.62755, half-width 0.32690: 0.30 to 0.95.
    assert (round(lo, 2), round(hi, 2)) == (0.30, 0.95)
    lo, hi = reviews.wilson(0, 10)
    # 0 of 10: centre 0.13877, half-width 0.13877: the interval is 0 to 0.2775, not a point.
    assert lo == pytest.approx(0, abs=1e-12) and hi == pytest.approx(0.2775, abs=1e-4)
    # An exact one-sided 95 % bound on 0 of 29 is 1 - 0.05 ** (1 / 29) = 0.0981; Wilson would give 0.117.
    assert reviews.clopper_pearson_upper(0, 29) == pytest.approx(1 - 0.05 ** (1 / 29), abs=1e-9)
    assert reviews.clopper_pearson_upper(29, 29) == 1.0 and reviews.clopper_pearson_upper(0, 0) is None


def test_a_stratum_with_no_defect_has_an_interval_that_is_not_a_point(tmp_path):
    folder = fresh(tmp_path, [("r1", "checks", {})])
    for n in range(10):
        finding(folder, f"f{n}", "item-a", "cat-1", location=f"l{n}")
        verdict(folder, f"v{n}", f"f{n}", "fine")
    p = reviews.report(folder)["layers"]["checks"]["precision"]
    assert (p["value"], p["method"]) == (0.0, "Wilson")
    assert p["interval"][0] == pytest.approx(0, abs=1e-12) and p["interval"][1] == pytest.approx(0.2775, abs=1e-4)


def test_the_work_saved_at_a_cutoff_gives_the_exact_bound_on_the_miss_rate(tmp_path):
    folder = fresh(tmp_path, [("r2", "reviewer", {})])
    for n in range(29):
        finding(folder, f"f{n}", "item-a", "cat-1", review="r2", location=f"l{n}", confidence=0.9, confidence_kind="stated")
        verdict(folder, f"v{n}", f"f{n}", "defect", time_open_ms=6000)
    ws = {w["cutoff"]: w for w in reviews.report(folder)["work_saved"]}
    # All 29 findings sit at 0.9 and are defects, so none is fine: 0 of 29, bound 1 - 0.05 ** (1 / 29) = 0.0981, and 29 * 6 s = 2.9 min.
    w = ws[0.9]
    assert (w["accepted"]["total"], w["of_them_fine"]["total"], w["miss_rate"]) == (29, 0, 0.0)
    assert w["miss_rate_upper_bound"] == pytest.approx(1 - 0.05 ** (1 / 29), abs=1e-9)
    assert w["time_open_ms"]["total"] == 29 * 6000
    assert (ws[0.95]["accepted"]["total"], ws[0.95]["miss_rate_upper_bound"]) == (0, None)


def test_agreement_counts_a_shared_key_and_leaves_out_a_cell_only_one_layer_covered(tmp_path):
    folder = fresh(tmp_path, [("r1", "checks", {}), ("r2", "reviewer", {"covers": ["cat-1"]})])
    for fid, item, cat, rv in (("a1", "item-a", "cat-1", "r1"), ("a2", "item-b", "cat-1", "r1"), ("a3", "item-d", "cat-2", "r1"),
                               ("b1", "item-a", "cat-1", "r2"), ("b2", "item-c", "cat-1", "r2")):
        finding(folder, fid, item, cat, review=rv)
    [a] = reviews.report(folder)["agreement"]
    # Cat-2 was covered by one layer only, so a3 is left out. Keys: item-a both, item-b and item-c one each: 1 shared of 3.
    # Cells: 8 items * 1 category = 8; both 1, only checks 1, only reviewer 1, neither 5; po = 6/8, pe = 0.75 * 0.75 + 0.25 * 0.25 = 0.625.
    assert (a["shared"]["total"], a["raised_by_either"]["total"], a["cells"]) == (1, 3, 8)
    assert a["kappa"] == pytest.approx((0.75 - 0.625) / (1 - 0.625))


def test_seed_recall_is_per_category_and_size_class_and_a_seeded_finding_is_in_no_main_figure(tmp_path):
    scope = [*ITEMS, "item-s", "item-t"]
    folder = fresh(tmp_path, [("r1", "checks", {"scope": scope}), ("r2", "reviewer", {"scope": scope})], seeds=True)
    seeds = seeds_folder(tmp_path, items=("item-s", "item-t"))
    finding(folder, "fs", "item-s", "cat-1", location="x")  # caught by checks; the seed's location is x
    finding(folder, "f1", "item-a", "cat-1")
    rep = reviews.report(folder, seeds_dir=seeds)
    # Checks caught item-s and missed item-t: 1 of 2; reviewer raised nothing: 0 of 2. Both for cat-1 and size small, never pooled.
    rec = {x["layer"]: x for x in rep["seeds"] if x["kind"] == "recall"}
    assert {(x["category"], x["size_class"]) for x in rec.values()} == {("cat-1", "small")}
    assert [(rec[n]["numerator"]["total"], rec[n]["denominator"]["total"]) for n in ("checks", "reviewer")] == [(1, 2), (0, 2)]
    # The seeded finding is in no figure of the pipeline: checks raised only f1.
    assert ids_of(rep["layers"]["checks"]["raised"]) == ["f1"]


def test_a_folder_that_says_seeds_true_is_refused_without_the_seeds_folder(tmp_path, capsys):
    folder = fresh(tmp_path, [("r1", "checks", {})], seeds=True)
    with pytest.raises(reviews.ReviewsError, match="seeds"):
        reviews.report(folder)
    assert main(["reviews", "report", str(folder)]) == 2
    assert "seeds" in capsys.readouterr().err
    assert main(["reviews", "report", str(folder), "--seeds", str(seeds_folder(tmp_path))]) == 0


def test_the_unflagged_draw_adds_its_defect_to_the_estimated_defects_by_its_weight(tmp_path):
    folder = round_one(tmp_path)
    verdict(folder, "v1", "f1", "defect")
    drawn = audit(folder, of="unflagged", rate=0.5, minimum=1)["drawn"]
    assert len(drawn) == 1  # item-g and item-h are the unflagged population; 1 of 2 drawn, so weight 2
    reviews.append(folder, {"kind": "defect", "id": "e1", "subject": "subj", "item": drawn[0], "category": "cat-1", "location": "x",
                            "found_by": "audit", "introduced_in": "c1"})
    rep = reviews.report(folder)
    lay = rep["layers"]["checks"]
    # Known units: f1 only (1 of 1). Estimated: checks raised f1, and the drawn defect stands for 2 more: 1 of 1 + 2 = 3.
    assert (lay["recall"]["numerator"]["total"], lay["recall"]["denominator"]["total"]) == (1, 1)
    assert (lay["estimated_recall"]["numerator"]["total"], lay["estimated_recall"]["denominator"]["total"]) == (1, 3)
    assert [(e["id"], e["kind"], e["weight"]) for e in rep["escapes"]] == [("e1", "found by the unflagged audit", 2.0)]


def test_an_arm_sets_no_final_state_and_is_scored_by_key_against_the_blind_verdicts(tmp_path):
    folder = round_one(tmp_path)
    reviews.append(folder, review_record("ra", "checks", arm="alt"))
    for fid, item, cat in (("g1", "item-a", "cat-1"), ("g2", "item-b", "cat-1"), ("g3", "item-c", "cat-2"), ("g4", "item-h", "cat-1")):
        finding(folder, fid, item, cat, review="ra")
    audit(folder)
    verdict(folder, "v1", "f1", "defect")
    verdict(folder, "v2", "f2", "fine")
    rep = reviews.report(folder)
    # The arm's findings are not the layer's: checks raised 6, not 10. By key: g1 is f1 (defect), g2 is f2 (fine, weight 1 as the draw
    # took all); g3 is f3, which has no verdict yet, and g4 matches no pipeline finding.
    assert rep["layers"]["checks"]["raised"]["total"] == 6
    [arm] = rep["arms"]
    assert (arm["arm"], arm["raised"]["total"]) == ("alt", 4)
    assert (arm["precision"]["numerator"]["total"], arm["precision"]["denominator"]["total"]) == (1, 2)
    assert ids_of(arm["unmatched"]) == ["g3", "g4"]


def test_the_report_renders_and_the_command_writes_json(tmp_path, capsys):
    folder, _ = weighted(tmp_path)
    out = tmp_path / "out.json"
    assert main(["reviews", "report", str(folder), "--json", str(out), "--cutoffs", "0.5,0.9"]) == 0
    text = capsys.readouterr().out
    assert "precision of raised findings" in text and "95 % interval" in text
    assert [w["cutoff"] for w in json.loads(out.read_text())["work_saved"]] == [0.5, 0.9]
    assert json.loads(out.read_text())["header"]["package_version"]


def test_the_presence_rule_follows_git_ancestry_and_the_fix(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout.strip()

    git("init", "-q", "-b", "main")
    for k, v in (("core.hooksPath", "/dev/null"), ("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        git("config", k, v)
    shas = []
    for n in range(1, 6):
        (repo / "a.txt").write_text(str(n))
        git("add", "a.txt")
        git("commit", "-q", "-m", f"c{n}")
        shas.append(git("rev-parse", "HEAD"))
    c1, c2, c3, c4, c5 = shas
    folder = fresh(tmp_path, [("r1", "checks", {"commit": c1}), ("r2", "reviewer", {"commit": c3}), ("r3", "final", {"commit": c5})])
    reviews.append(folder, {"kind": "defect", "id": "e1", "subject": "subj", "item": "item-a", "category": "cat-1", "location": "x",
                            "found_by": "owner", "introduced_in": c2, "fixed_in": c4})
    # The defect lives in c2 and c3 only: c1 is before it, c5 is after the fix. Only the pass at c3 is charged.
    [e] = reviews.report(folder, repo=repo)["escapes"]
    assert e["passes"] == ["r2"]
