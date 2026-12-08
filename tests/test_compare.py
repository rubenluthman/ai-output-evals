import pytest

from ai_output_evals.compare import BASELINE_SCHEMA, RUN_SCHEMA, CompareError, compare, make_baseline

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


def test_identical_run_is_all_same():
    r = compare(BASE_RUN, make_baseline(BASE_RUN))
    assert r.ok and set(statuses(r).values()) == {"same"}


def test_worse_and_better_respect_direction():
    base = make_baseline(BASE_RUN)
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
    base = make_baseline(run([row("a", 1, 0.9, 0), row("a", 2, 0.5, 0), row("a", 3, 0.7, 0)]))  # sd 0.2
    now = run([row("a", 1, 0.5, 0), row("a", 2, 0.5, 0), row("a", 3, 0.5, 0)])  # mean 0.5, change -0.2
    assert statuses(compare(now, base))[("a", "grounding")] == "same"  # band is 0.4
    far = run([row("a", 1, 0.1, 0), row("a", 2, 0.1, 0), row("a", 3, 0.1, 0)])  # change -0.6
    assert statuses(compare(far, base))[("a", "grounding")] == "worse"


def test_tolerance_widens_the_band():
    base = make_baseline(run([row("a", 1, 0.9, 0)]))
    now = run([row("a", 1, 0.85, 0)])
    assert statuses(compare(now, base))[("a", "grounding")] == "worse"
    assert statuses(compare(now, base, tolerance=0.1))[("a", "grounding")] == "same"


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
    base = make_baseline(run([row("a", 1, 0.9, 0, "x"), row("a", 1, 0.5, 0, "y")]))
    now = run([row("a", 1, 0.9, 0, "x"), row("a", 1, 0.2, 0, "y")])
    s = {(c.condition, c.score): c.status for c in compare(now, base).changes}
    assert s[("x", "grounding")] == "same" and s[("y", "grounding")] == "worse"


def test_report_text_lists_only_changes():
    base = make_baseline(BASE_RUN)
    now = run([row("a", 1, 0.5, 1.0), row("a", 2, 0.5, 1.0), row("b", 1, 1.0, 0.0), row("b", 2, 0.8, 0.0)])
    text = compare(now, base).text()
    assert "WORSE" in text and "a / grounding" in text and "1 worse" in text
    assert "b / grounding" not in text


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


def hbase(h="p1"):
    return make_baseline(run([hrow("a", 1, 0.9, h), hrow("a", 2, 0.9, h)]))


def test_baseline_stores_sorted_distinct_prompt_hashes_and_skips_errors():
    bad = hrow("a", 3, 0.9, "zzz")
    bad["error"] = "boom"
    base = make_baseline(run([hrow("a", 1, 0.9, "p2"), hrow("a", 2, 0.9, "p1"), hrow("a", 4, 0.9, "p1"), bad, row("b", 1, 1.0, 0.0)]))
    by = {(e["case"], e["score"]): e for e in base["entries"]}
    assert by[("a", "grounding")]["prompt_hashes"] == ["p1", "p2"]
    assert by[("b", "grounding")]["prompt_hashes"] == []


def test_worse_with_changed_prompt_is_marked_and_still_fails():
    r = compare(run([hrow("a", 1, 0.5, "p2"), hrow("a", 2, 0.5, "p2")]), hbase())
    c = next(c for c in r.changes if c.score == "grounding")
    assert c.status == "worse" and c.prompt_changed and not r.ok
    assert "prompt changed since the baseline)" in r.text()
    assert "1 moved with a changed prompt" in r.text() and "rebuild the baseline" in r.text()


def test_better_with_changed_prompt_is_marked():
    r = compare(run([hrow("a", 1, 1.0, "p2"), hrow("a", 2, 1.0, "p2")]), hbase())
    c = next(c for c in r.changes if c.score == "grounding")
    assert c.status == "better" and c.prompt_changed and r.ok


def test_same_prompt_is_not_marked():
    r = compare(run([hrow("a", 1, 0.5, "p1"), hrow("a", 2, 0.5, "p1")]), hbase())
    assert not any(c.prompt_changed for c in r.changes)
    assert "changed prompt" not in r.text() and "rebuild the baseline" not in r.text()


def test_baseline_without_hashes_is_not_marked():
    base = hbase()
    for e in base["entries"]:
        del e["prompt_hashes"]
    r = compare(run([hrow("a", 1, 0.5, "p2"), hrow("a", 2, 0.5, "p2")]), base)
    assert statuses(r)[("a", "grounding")] == "worse" and not any(c.prompt_changed for c in r.changes)


def test_program_reporting_no_hash_is_not_marked():
    r = compare(run([hrow("a", 1, 0.5, None), hrow("a", 2, 0.5, None)]), hbase())
    assert not any(c.prompt_changed for c in r.changes)
    r = compare(run([row("a", 1, 0.5, 0.0), row("a", 2, 0.5, 0.0)]), hbase())
    assert not any(c.prompt_changed for c in r.changes)


def test_repeats_with_two_hashes_form_one_set():
    base = make_baseline(run([hrow("a", 1, 0.9, "p1"), hrow("a", 2, 0.9, "p2")]))
    same = compare(run([hrow("a", 1, 0.5, "p2"), hrow("a", 2, 0.5, "p1")]), base)
    assert not any(c.prompt_changed for c in same.changes)
    diff = compare(run([hrow("a", 1, 0.5, "p1"), hrow("a", 2, 0.5, "p3")]), base)
    assert any(c.prompt_changed for c in diff.changes)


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


def cbase(**kw):
    return make_baseline(run([crow("a", 1, 0.9, **kw), crow("a", 2, 0.9, **kw)]))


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
    r = compare(run([crow("a", 1, 0.5, key="k"), crow("a", 2, 0.5, key="k")]), cbase())
    c = next(c for c in r.changes if c.score == "grounding")
    assert c.status == "worse" and c.case_changed and not r.ok
    assert "case changed since the baseline)" in r.text()
    assert "1 moved with a changed case" in r.text() and "rescore the kept outputs" in r.text()


def test_better_with_changed_case_files_is_marked():
    r = compare(run([crow("a", 1, 1.0, {"case.json": "c2"}), crow("a", 2, 1.0, {"case.json": "c2"})]), cbase())
    c = next(c for c in r.changes if c.score == "grounding")
    assert c.status == "better" and c.case_changed and r.ok


def test_same_case_is_not_marked():
    r = compare(run([crow("a", 1, 0.5), crow("a", 2, 0.5)]), cbase())
    assert not any(c.case_changed for c in r.changes)
    assert "changed case" not in r.text() and "rescore the kept outputs" not in r.text()


def test_baseline_without_case_hashes_marks_nothing():
    base = cbase()
    for e in base["entries"]:
        del e["case_hashes"]
    r = compare(run([crow("a", 1, 0.5, key="k"), crow("a", 2, 0.5, key="k")]), base)
    assert statuses(r)[("a", "grounding")] == "worse" and not any(c.case_changed for c in r.changes)


def test_row_without_the_key_field_fingerprints_from_input_sha256():
    old = cbase()
    same = compare(run([crow("a", 1, 0.5, key=None), crow("a", 2, 0.5, key=None)]), old)
    assert not any(c.case_changed for c in same.changes)
    diff = compare(run([crow("a", 1, 0.5, {"case.json": "c9"}), crow("a", 2, 0.5, {"case.json": "c9"})]), old)
    assert any(c.case_changed for c in diff.changes)


def test_run_without_provenance_is_not_marked():
    r = compare(run([row("a", 1, 0.5, 0.0), row("a", 2, 0.5, 0.0)]), cbase())
    assert not any(c.case_changed for c in r.changes)
