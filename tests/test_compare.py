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
