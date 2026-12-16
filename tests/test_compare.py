import json

import pytest

from ai_output_evals.compare import BASELINE_SCHEMA, RUN_SCHEMA, CompareError, compare, make_baseline, shuffle_p

VERSIONS = {"grounding": "1", "unsupported": "1"}


def run(rows, versions=VERSIONS):
    return {"schema": RUN_SCHEMA, "scorer_versions": dict(versions), "rows": rows}


def row(case, repeat, grounding, unsupported, condition=""):
    return {"case": case, "condition": condition, "repeat": repeat,
            "scores": {"grounding": grounding, "unsupported": unsupported}}


BASE_RUN = run([
    row("a", 1, 0.9, 1.0), row("a", 2, 0.9, 1.0),
    row("b", 1, 1.0, 0.0), row("b", 2, 0.8, 0.0),
])


def test_baseline_records_mean_spread_and_direction():
    base = make_baseline(BASE_RUN)
    assert base["schema"] == BASELINE_SCHEMA
    by = {(e["case"], e["score"]): e for e in base["entries"]}
    assert by[("a", "grounding")]["mean"] == pytest.approx(0.9) and by[("a", "grounding")]["sd"] == 0
    assert by[("b", "grounding")]["mean"] == pytest.approx(0.9)
    assert by[("b", "grounding")]["sd"] == pytest.approx(0.141421, abs=1e-6)
    assert base["higher_is_better"] == {"grounding": True, "unsupported": False}


def statuses(report):
    return {(c.case, c.score): c.status for c in report.changes}


def verdicts(report):
    return {(v.condition, v.score): v.status for v in report.verdicts}


def old(baseline):
    """The baseline as releases before per-repeat values wrote it, so the band rule applies."""
    for e in baseline["entries"]:
        del e["values"]
    return baseline


def graded(values, condition=""):
    """A run from {case: [(grounding, unsupported), ...]}, one repeat per pair."""
    return run([row(c, i + 1, g, u, condition) for c, pairs in values.items() for i, (g, u) in enumerate(pairs)])


def five(a_g, a_u, b_g, b_u):
    return graded({"a": [(a_g, a_u)] * 5, "b": [(b_g, b_u)] * 5})


def test_identical_run_is_all_same():
    r = compare(BASE_RUN, make_baseline(BASE_RUN))
    assert r.ok and verdicts(r) == {("", "grounding"): "same", ("", "unsupported"): "same"}


def test_worse_and_better_respect_direction():
    base = make_baseline(five(0.9, 1.0, 0.9, 1.0))
    r = compare(five(0.5, 3.0, 0.5, 3.0), base)  # grounding down, unsupported up
    assert verdicts(r) == {("", "grounding"): "worse", ("", "unsupported"): "worse"}
    assert not r.ok and len(r.worse) == 2
    better = compare(five(1.0, 0.0, 1.0, 0.0), base)
    assert verdicts(better) == {("", "grounding"): "better", ("", "unsupported"): "better"}
    assert better.ok


def test_an_old_baseline_still_respects_direction():
    base = old(make_baseline(BASE_RUN))
    now = run([
        row("a", 1, 0.5, 3.0), row("a", 2, 0.5, 3.0),   # grounding down (worse), unsupported up (worse)
        row("b", 1, 1.0, 0.0), row("b", 2, 1.0, 0.0),   # b grounding up by 0.1 but within its own spread band
    ])
    r = compare(now, base)
    s = statuses(r)
    assert s[("a", "grounding")] == "worse"
    assert s[("a", "unsupported")] == "worse"
    assert s[("b", "grounding")] == "same"  # change 0.1 <= 2 * sd(0.1414)
    assert not r.ok and len(r.worse) == 2
    better = compare(run([row("a", 1, 1.0, 0.0), row("a", 2, 1.0, 0.0), row("b", 1, 1.0, 0.0), row("b", 2, 0.8, 0.0)]), base)
    assert statuses(better)[("a", "grounding")] == "better"
    assert statuses(better)[("a", "unsupported")] == "better"
    assert better.ok


def test_noise_from_repeats_is_not_called_change():
    spread = [0.9, 0.5, 0.7]
    base = make_baseline(graded({c: [(v, 0) for v in spread] for c in "ab"}))
    near = graded({c: [(v, 0) for v in (0.5, 0.8, 0.7)] for c in "ab"})
    assert verdicts(compare(near, base))[("", "grounding")] == "same"
    far = graded({c: [(0.1, 0)] * 3 for c in "ab"})
    assert verdicts(compare(far, base))[("", "grounding")] == "worse"


def test_an_old_baseline_keeps_the_band():
    base = old(make_baseline(run([row("a", 1, 0.9, 0), row("a", 2, 0.5, 0), row("a", 3, 0.7, 0)])))  # sd 0.2
    now = run([row("a", 1, 0.5, 0), row("a", 2, 0.5, 0), row("a", 3, 0.5, 0)])  # mean 0.5, change -0.2
    assert statuses(compare(now, base))[("a", "grounding")] == "same"  # band is 0.4
    far = run([row("a", 1, 0.1, 0), row("a", 2, 0.1, 0), row("a", 3, 0.1, 0)])  # change -0.6
    assert statuses(compare(far, base))[("a", "grounding")] == "worse"


def test_tolerance_larger_than_the_change_makes_it_same():
    base = make_baseline(five(0.9, 0, 0.9, 0))
    now = five(0.85, 0, 0.85, 0)
    assert verdicts(compare(now, base))[("", "grounding")] == "worse"
    assert compare(now, base).verdicts[0].p < 0.01
    assert verdicts(compare(now, base, tolerance=0.1))[("", "grounding")] == "same"


def test_tolerance_widens_the_old_band():
    base = old(make_baseline(run([row("a", 1, 0.9, 0)])))
    now = run([row("a", 1, 0.85, 0)])
    assert statuses(compare(now, base))[("a", "grounding")] == "worse"
    assert statuses(compare(now, base, tolerance=0.1))[("a", "grounding")] == "same"


def test_equal_baseline_values_against_varied_ones_with_the_same_middle_are_same():
    base = make_baseline(graded({c: [(0.8, 0)] * 3 for c in "abcd"}))
    now = graded({c: [(v, 0) for v in (0.7, 0.8, 0.95)] for c in "abcd"})
    assert verdicts(compare(now, base))[("", "grounding")] == "same"


def test_a_shift_too_small_for_each_case_is_worse_over_all_cases():
    levels = [0.8, 0.85, 0.9, 0.95, 1.0]  # sd 0.079 in each case, so a case's band is 0.158
    base = make_baseline(graded({c: [(v, 0) for v in levels] for c in "abcd"}))
    r = compare(graded({c: [(v - 0.09, 0) for v in levels] for c in "abcd"}), base)
    assert verdicts(r)[("", "grounding")] == "worse"
    assert [c.case for c in r.verdicts[0].cases] == list("abcd")


def test_cases_at_different_levels_with_unequal_repeats_are_same():
    low, high = [0.10, 0.11, 0.12], [0.88, 0.90, 0.92]
    base = make_baseline(graded({"a": [(v, 0) for v in low], "b": [(v, 0) for v in high * 4]}))
    now = graded({"a": [(v, 0) for v in [0.10, 0.11, 0.13] * 4], "b": [(v, 0) for v in high]})
    assert verdicts(compare(now, base))[("", "grounding")] == "same"


def test_one_repeat_against_one_cannot_tell_and_does_not_fail(tmp_path, capsys):
    from ai_output_evals import cli

    (tmp_path / "base.json").write_text(json.dumps(make_baseline(run([row("a", 1, 0.9, 0), row("b", 1, 0.9, 0)]))))
    (tmp_path / "now.json").write_text(json.dumps(run([row("a", 1, 0.5, 0), row("b", 1, 0.5, 0)])))
    assert cli.main(["compare", str(tmp_path / "now.json"), str(tmp_path / "base.json")]) == 0
    out = capsys.readouterr().out
    assert "CAN'T TELL - / grounding: too few repeats (change -0.4 over 2 cases)\n" in out
    assert "0 worse, 0 better, 1 unchanged, 1 can't tell," in out


def test_a_lower_is_better_score_that_rises_is_worse():
    r = compare(five(0.9, 2.0, 0.9, 2.0), make_baseline(five(0.9, 0.0, 0.9, 0.0)))
    assert verdicts(r) == {("", "grounding"): "same", ("", "unsupported"): "worse"}


def test_an_old_baseline_reports_as_before_plus_one_line():
    base = old(make_baseline(BASE_RUN))
    text = compare(run([row("a", 1, 0.5, 1.0), row("a", 2, 0.5, 1.0), row("b", 1, 1.0, 0.0), row("b", 2, 0.8, 0.0)]), base).text()
    assert text == (
        "WORSE    - / a / grounding: 0.9 -> 0.5 (change -0.4, noise band 0)\n"
        "1 worse, 0 better, 3 unchanged, 0 rows with errors (left out of the averages)\n"
        "the baseline has no per-repeat values; rebuild it to use the shuffle test"
    )
    assert "per-repeat" not in compare(BASE_RUN, make_baseline(BASE_RUN)).text()


def test_baseline_keeps_each_repeat_in_row_order():
    r = graded({"a": [(0.3, 2), (0.1, 0), (0.2, 1)]})
    by = {e["score"]: e["values"] for e in make_baseline(r)["entries"]}
    assert by == {"grounding": [0.3, 0.1, 0.2], "unsupported": [2.0, 0.0, 1.0]}


def test_exact_p_counts_every_labeling():
    apart = [([0.0] * 5, [1.0] * 5)]  # only the observed labeling and its mirror reach the change
    assert shuffle_p(apart) == 2 / 252


def test_random_shuffles_count_the_observed_labeling():
    # 63504 labelings, so shuffles are drawn; none of them reaches the change.
    apart = [([0.0] * 5, [1.0] * 5)] * 2
    assert shuffle_p(apart) == 1 / 10001


def test_exact_and_random_paths_agree_near_the_threshold():
    pools = [([0.1, 0.2, 0.3, 0.4, 0.5], [0.45, 0.55, 0.6, 0.65, 0.35]), ([0.5, 0.6, 0.7], [0.7, 0.8, 0.9])]
    exact = shuffle_p(pools)
    assert 0.005 < exact < 0.015
    assert shuffle_p(pools, exact_limit=0) == pytest.approx(exact, abs=0.002)


@pytest.mark.parametrize("tolerance", [-0.1, float("nan"), float("inf"), float("-inf")])
def test_tolerance_must_be_finite_and_not_negative(tolerance):
    with pytest.raises(CompareError, match="tolerance"):
        compare(BASE_RUN, make_baseline(BASE_RUN), tolerance=tolerance)


def test_missing_case_counts_as_worse_and_new_case_is_listed():
    base = make_baseline(BASE_RUN)
    now = run([row("a", 1, 0.9, 1.0), row("a", 2, 0.9, 1.0), row("c", 1, 1.0, 0.0)])
    r = compare(now, base)
    s = statuses(r)
    assert s[("b", "grounding")] == "missing" and s[("c", "grounding")] == "new"
    assert not r.ok


def test_differing_scorer_versions_are_refused():
    base = make_baseline(BASE_RUN)
    with pytest.raises(CompareError, match="grounding"):
        compare(run(BASE_RUN["rows"], {"grounding": "2", "unsupported": "1"}), base)


def test_conditions_are_compared_separately():
    def both(x, y):
        return run([row("a", i, x, 0, "x") for i in range(1, 6)] + [row("a", i, y, 0, "y") for i in range(1, 6)])

    s = verdicts(compare(both(0.9, 0.2), make_baseline(both(0.9, 0.5))))
    assert s[("x", "grounding")] == "same" and s[("y", "grounding")] == "worse"


def test_report_text_lists_only_changes():
    base = make_baseline(five(0.9, 1.0, 1.0, 0.0))
    text = compare(five(0.5, 1.0, 1.0, 0.0), base).text()
    assert "WORSE    - / grounding: change -0.2 over 2 cases (p " in text and "1 worse" in text
    assert "\n    a: 0.9 -> 0.5 (change -0.4)\n    b: 1 -> 1 (change +0)\n" in text
    assert "- / unsupported" not in text


def test_wrong_files_are_refused():
    with pytest.raises(CompareError):
        compare({}, {})


def test_errored_rows_are_reported_beside_the_averages():
    bad = row("b", 2, None, None)
    bad["scores"] = {}
    bad["error"] = "exit 1: boom"
    now = run([row("a", 1, 0.9, 1.0), row("a", 2, 0.9, 1.0), row("b", 1, 1.0, 0.0), bad])
    r = compare(now, make_baseline(BASE_RUN))
    assert [(e["case"], e["repeat"], e["error"]) for e in r.errors] == [("b", 2, "exit 1: boom")]
    assert not r.ok
    assert "ERROR" in r.text() and "b" in r.text() and "exit 1: boom" in r.text()


def hrow(case, repeat, grounding, h, condition=""):
    r = row(case, repeat, grounding, 0.0, condition)
    r["provenance"] = {"program": {"prompt_hash": h}}
    return r


def hreps(grounding, h, n=5):
    return [hrow("a", i, grounding, h) for i in range(1, n + 1)]


def hbase(h="p1"):
    return make_baseline(run(hreps(0.9, h)))


def test_baseline_stores_sorted_distinct_prompt_hashes_and_skips_errors():
    bad = hrow("a", 3, 0.9, "zzz")
    bad["error"] = "boom"
    base = make_baseline(run([hrow("a", 1, 0.9, "p2"), hrow("a", 2, 0.9, "p1"), hrow("a", 4, 0.9, "p1"), bad, row("b", 1, 1.0, 0.0)]))
    by = {(e["case"], e["score"]): e for e in base["entries"]}
    assert by[("a", "grounding")]["prompt_hashes"] == ["p1", "p2"]
    assert by[("b", "grounding")]["prompt_hashes"] == []


def test_worse_with_changed_prompt_is_marked_and_still_fails():
    r = compare(run(hreps(0.5, "p2")), hbase())
    c = grounding(r)
    assert c.status == "worse" and c.prompt_changed and not r.ok
    assert "prompt changed since the baseline)" in r.text()
    assert "1 moved with a changed prompt" in r.text() and "rebuild the baseline" in r.text()


def test_better_with_changed_prompt_is_marked():
    r = compare(run(hreps(1.0, "p2")), hbase())
    c = grounding(r)
    assert c.status == "better" and c.prompt_changed and r.ok


def test_same_prompt_is_not_marked():
    r = compare(run(hreps(0.5, "p1")), hbase())
    assert not any(c.prompt_changed for c in r.verdicts)
    assert "changed prompt" not in r.text() and "rebuild the baseline" not in r.text()


def test_baseline_without_hashes_is_not_marked():
    base = hbase()
    for e in base["entries"]:
        del e["prompt_hashes"]
    r = compare(run(hreps(0.5, "p2")), base)
    assert grounding(r).status == "worse" and not any(c.prompt_changed for c in r.verdicts)


def test_program_reporting_no_hash_is_not_marked():
    r = compare(run(hreps(0.5, None)), hbase())
    assert not any(c.prompt_changed for c in r.verdicts)
    r = compare(run([row("a", 1, 0.5, 0.0), row("a", 2, 0.5, 0.0)]), hbase())
    assert not any(c.prompt_changed for c in r.verdicts)


def test_repeats_with_two_hashes_form_one_set():
    def two(grounding, h1, h2):
        return run([hrow("a", i, grounding, h1 if i % 2 else h2) for i in range(1, 6)])

    base = make_baseline(two(0.9, "p1", "p2"))
    same = compare(two(0.5, "p2", "p1"), base)
    assert grounding(same).status == "worse" and not any(c.prompt_changed for c in same.verdicts)
    diff = compare(two(0.5, "p1", "p3"), base)
    assert any(c.prompt_changed for c in diff.verdicts)


def test_an_old_baseline_still_marks_a_changed_prompt():
    r = compare(run(hreps(0.5, "p2")), old(hbase()))
    assert next(c for c in r.changes if c.score == "grounding").prompt_changed
    assert "prompt changed since the baseline)" in r.text() and "1 moved with a changed prompt" in r.text()


def held(data, value=True, **extra):
    return {**data, "held_out": value, **extra}


def test_baseline_copies_the_set_and_a_run_without_one_is_everyday():
    assert make_baseline(held(BASE_RUN))["held_out"] is True
    assert make_baseline(BASE_RUN)["held_out"] is False


def test_files_from_before_the_field_still_compare():
    base = make_baseline(BASE_RUN)
    del base["held_out"]
    assert "held_out" not in BASE_RUN and "left_out" not in BASE_RUN
    r = compare(BASE_RUN, base)
    assert r.ok and r.text().startswith("0 worse")
    assert compare(held(BASE_RUN, False, left_out=[]), base).ok


@pytest.mark.parametrize("run_set, base_set, run_name, base_name", [
    (False, True, "everyday", "held-out"),
    (True, False, "held-out", "everyday"),
])
def test_different_sets_are_refused(run_set, base_set, run_name, base_name):
    message = (f"the run holds the {run_name} cases but the baseline holds the {base_name} cases; "
               f"compare it with a baseline of {run_name} cases")
    with pytest.raises(CompareError, match=message):
        compare(held(BASE_RUN, run_set), make_baseline(held(BASE_RUN, base_set)))


ONLY_A = [row("a", 1, 0.9, 1.0), row("a", 2, 0.9, 1.0)]


def test_a_case_that_moved_to_the_other_set_does_not_fail():
    r = compare(held(run(ONLY_A), False, left_out=["b"]), make_baseline(BASE_RUN))
    assert statuses(r)[("b", "grounding")] == "moved" and statuses(r)[("b", "unsupported")] == "moved"
    assert r.ok and not r.worse
    text = r.text()
    assert "MOVED    - / b / grounding: in the other set now\n" in text
    assert "0 worse" in text and ", 2 moved to the other set\n" in text
    assert text.endswith("rebuild the baseline to drop cases that moved to the other set")


def test_a_missing_case_that_was_not_left_out_still_fails():
    r = compare(held(run(ONLY_A), False, left_out=["z"]), make_baseline(BASE_RUN))
    assert statuses(r)[("b", "grounding")] == "missing" and not r.ok
    assert "MISSING" in r.text() and "other set" not in r.text()


def test_a_case_that_ran_is_never_called_moved():
    now = run([row("a", 1, 0.9, 1.0), row("b", 1, 1.0, 0.0)])
    del now["rows"][1]["scores"]["grounding"]
    r = compare(held(now, False, left_out=["b"]), make_baseline(BASE_RUN))
    assert statuses(r)[("b", "grounding")] == "missing" and not r.ok


def test_a_held_out_summary_says_so():
    r = compare(held(BASE_RUN), make_baseline(held(BASE_RUN)))
    assert r.text().startswith("held-out cases: 0 worse")


def _log(samples, ids, epochs=1, condition="c"):
    from types import SimpleNamespace as NS

    return NS(
        samples=samples,
        eval=NS(dataset=NS(sample_ids=ids), config=NS(epochs=epochs), metadata={"ai_output_evals_condition": condition}),
    )


def _sample(id, epoch=1, error=None, score_error=None):
    from types import SimpleNamespace as NS

    scores = {"output_evals": NS(value={}, metadata={"error": score_error})} if score_error else {}
    return NS(id=id, epoch=epoch, scores=scores, metadata={"condition": "c"}, error=NS(message=error) if error else None)


def test_rows_from_log_reads_the_sample_error_when_the_score_has_none():
    from ai_output_evals.export import rows_from_log

    rows = rows_from_log(_log([_sample("a", error="ValueError('x')"), _sample("b", score_error="exit 3: y")], ["a", "b"]))
    assert [r["error"] for r in rows] == ["ValueError('x')", "exit 3: y"]


def test_rows_from_log_adds_a_row_for_each_case_and_repeat_that_never_ran():
    from ai_output_evals.export import rows_from_log

    rows = rows_from_log(_log([_sample("a", 1, error="boom")], ["a", "b"], epochs=2))
    assert sorted((r["case"], r["repeat"], r["error"]) for r in rows) == [
        ("a", 1, "boom"),
        ("a", 2, "not run: the run stopped after an error"),
        ("b", 1, "not run: the run stopped after an error"),
        ("b", 2, "not run: the run stopped after an error"),
    ]
    assert all(r["condition"] == "c" for r in rows)


def test_rows_from_log_without_sample_ids_adds_nothing():
    from ai_output_evals.export import rows_from_log

    assert len(rows_from_log(_log([_sample("a")], None))) == 1


def test_a_run_with_no_scored_row_makes_no_baseline():
    # An empty baseline would pass every later run.
    failed = {"case": "a", "condition": "", "repeat": 1, "scores": {}, "error": "cannot start 'x': No such file or directory"}
    for rows in ([failed], []):
        with pytest.raises(CompareError, match="no row"):
            make_baseline(run(rows))


def crow(case, repeat, grounding, inputs=None, key="absent"):
    r = row(case, repeat, grounding, 0.0)
    r["provenance"] = {"input_sha256": inputs if inputs is not None else {"case.json": "c1"}}
    if key != "absent":
        r["answer_key_sha256"] = key
    return r


def creps(grounding, inputs=None, key="absent"):
    return [crow("a", i, grounding, inputs, key) for i in range(1, 6)]


def cbase(**kw):
    return make_baseline(run(creps(0.9, **kw)))


def grounding(report):
    return next(v for v in report.verdicts if v.score == "grounding")


def test_baseline_stores_sorted_distinct_case_hashes_and_skips_errors():
    bad = crow("a", 3, 0.9, {"case.json": "zzz"})
    bad["error"] = "boom"
    base = make_baseline(run([crow("a", 1, 0.9, key="k2"), crow("a", 2, 0.9, key="k1"), bad, row("b", 1, 1.0, 0.0)]))
    by = {(e["case"], e["score"]): e for e in base["entries"]}
    assert len(by[("a", "grounding")]["case_hashes"]) == 2
    assert by[("a", "grounding")]["case_hashes"] == sorted(by[("a", "grounding")]["case_hashes"])
    assert by[("b", "grounding")]["case_hashes"] == []


def test_fingerprint_is_stable_across_repeats_of_one_case():
    base = make_baseline(run([crow("a", 1, 0.9, {"x": "1", "y": "2"}), crow("a", 2, 0.9, {"y": "2", "x": "1"})]))
    assert len(base["entries"][0]["case_hashes"]) == 1


def test_worse_with_changed_key_is_marked_and_still_fails():
    r = compare(run(creps(0.5, key="k")), cbase())
    c = grounding(r)
    assert c.status == "worse" and c.case_changed and not r.ok
    assert "case changed since the baseline)" in r.text()
    assert "1 moved with a changed case" in r.text() and "rescore the kept outputs" in r.text()


def test_better_with_changed_case_files_is_marked():
    r = compare(run(creps(1.0, {"case.json": "c2"})), cbase())
    c = grounding(r)
    assert c.status == "better" and c.case_changed and r.ok


def test_same_case_is_not_marked():
    r = compare(run(creps(0.5)), cbase())
    assert not any(c.case_changed for c in r.verdicts)
    assert "changed case" not in r.text() and "rescore the kept outputs" not in r.text()


def test_baseline_without_case_hashes_marks_nothing():
    base = cbase()
    for e in base["entries"]:
        del e["case_hashes"]
    r = compare(run(creps(0.5, key="k")), base)
    assert grounding(r).status == "worse" and not any(c.case_changed for c in r.verdicts)


def test_row_without_the_key_field_fingerprints_from_input_sha256():
    old = cbase()
    same = compare(run(creps(0.5, key=None)), old)
    assert not any(c.case_changed for c in same.verdicts)
    diff = compare(run(creps(0.5, {"case.json": "c9"})), old)
    assert any(c.case_changed for c in diff.verdicts)


def test_run_without_provenance_is_not_marked():
    r = compare(run([row("a", 1, 0.5, 0.0), row("a", 2, 0.5, 0.0)]), cbase())
    assert not any(c.case_changed for c in r.verdicts)
