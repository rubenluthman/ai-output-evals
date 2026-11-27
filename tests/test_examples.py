"""Every Bergman example: the scores of the reference note and of each planted-error variant must equal
the expected scores in expected.json, which were worked out by hand (see docs/examples.md)."""

import json
from pathlib import Path

import pytest

from ai_output_evals.replay import build_output
from ai_output_evals.runner import find_cases
from ai_output_evals.scorers import Output, round6, score_all

ROOT = Path(__file__).resolve().parent.parent / "examples" / "bergman"
CASES = find_cases(ROOT)


def scores_for(folder, variant):
    raw = build_output(folder.path, variant)
    results = score_all(folder.case, Output(raw["note"], raw["answers"], raw["transcript"]))
    return {n: round6(r.value) for n, r in results.items()}


def test_six_cases_in_two_languages():
    assert len(CASES) == 6
    assert {c.case.language for c in CASES} == {"en", "sv"}


@pytest.mark.parametrize("folder", CASES, ids=lambda f: f.id)
def test_expected_scores(folder):
    expected = json.loads((folder.path / "expected.json").read_text())
    assert set(expected) == {"reference", *json.loads((folder.path / "variants.json").read_text())}
    for variant, want in expected.items():
        assert scores_for(folder, variant) == want, variant
