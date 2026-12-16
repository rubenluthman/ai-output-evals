"""Tests for ``picks``. Every expected number is worked out by hand from the made-up fixture.

The options are keep, swap and skip, with keep as the default. A label says which option is
right: K keep, S swap, N skip, E either keep or swap. ``ab`` and ``ba`` are the same model with
the options given in two orders.

        label  ab pick    ba pick    average of ab and ba
    r1  K      keep 0.8   keep 0.8   keep 0.8
    r2  K      swap 0.7   keep 0.6   swap 0.5
    r3  E      skip 0.7   skip 0.5   skip 0.6
    r4  S      swap 0.4   swap 0.7   swap 0.55    (ab ties swap with keep; swap comes first)
    r5  N      skip 1.0   skip 1.0   skip 1.0
    r6  S      swap 0.65  keep 0.55  swap 0.5
    r7  N      keep 0.9   skip 0.8   keep 0.5
    r8  E      swap 0.55  swap 0.55  swap 0.55
"""

from pathlib import Path

import pytest

from ai_output_evals import picks
from ai_output_evals.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "picks"
PICKS = FIXTURE / "picks.jsonl"
LABELS = FIXTURE / "labels.txt"
RULE = FIXTURE / "rule.txt"
ACCEPT = {"K": ["keep"], "S": ["swap"], "N": ["skip"], "E": ["keep", "swap"]}
ACCEPT_ARGS = ["--accept", "K=keep", "S=swap", "N=skip", "E=keep,swap"]


@pytest.fixture
def data():
    return picks.load(PICKS, LABELS, ACCEPT)


def test_a_cutoff_takes_the_rows_at_it_and_above(data):
    # ab, confidence 0.7 or more: r1 .8, r2 .7, r3 .7, r5 1.0, r7 .9. Right: r1, r5.
    assert picks.at_cutoff(data, "ab", 0.7, "keep") == picks.Cutoff(settled=5, right=2, wrong=3, left=3, overruled=1)
    # At 0 every row counts. Right: r1, r4, r5, r6, r8.
    assert picks.at_cutoff(data, "ab", 0.0, "keep") == picks.Cutoff(settled=8, right=5, wrong=3, left=0, overruled=1)


def test_overruled_counts_only_rows_where_the_default_alone_was_right(data):
    # r2 (K, picked swap) counts. r3 (E, picked skip) has two right answers and does not.
    assert picks.at_cutoff(data, "ab", 0.0, "keep").overruled == 1
    assert picks.at_cutoff(data, "ab", 0.0, None).overruled is None


def test_a_tie_takes_the_first_option_in_the_lines_order(data):
    # r4 ab is {"swap": 0.4, "keep": 0.4, ...}: swap comes first, though keep sorts first.
    assert picks.pick(data.rows[3].probs["ab"]) == ("swap", 0.4)


def test_calibration_bins_are_closed_below_and_add_up_to_a_cutoff(data):
    # ab confidences: .4 right; .55 right; .65 right; .7 .7 both wrong; .8 right; .9 wrong, 1.0 right.
    bins = picks.calibration(data, "ab")
    assert [(b.low, b.rows) for b in bins] == [(0.4, 1), (0.5, 1), (0.6, 1), (0.7, 2), (0.8, 1), (0.9, 2)]
    assert [b.share for b in bins] == [1, 1, 1, 0, 1, 0.5]
    assert [b.confidence for b in bins] == pytest.approx([0.4, 0.55, 0.65, 0.7, 0.8, 0.95])
    for cutoff in (0.0, 0.5, 0.7, 0.9):
        assert sum(b.rows for b in bins if b.low >= cutoff or cutoff == 0) == picks.at_cutoff(data, "ab", cutoff, None).settled
    # ECE = (.6 + .45 + .35 + 2 x .7 + .2 + 2 x .45) / 8 = 3.9 / 8
    assert picks.calibration_error(bins) == pytest.approx(0.4875)


def test_the_budget_ranking_keeps_file_order_on_ties(data):
    # Highest P(skip) on ab: r5 1.0, r3 .7, r4 .2, then r1, r2, r6 and r8 all at .1.
    assert picks.top(data, "ab", "skip", 4) == ["r5", "r3", "r4", "r1"]
    # Lowest P(keep): r5 0, r3 .1, r2 .2.
    assert picks.top(data, "ab", "keep", 3, lowest=True) == ["r5", "r3", "r2"]
    # ba has r3 and r7 both at P(keep) .1.
    assert picks.top(data, "ba", "keep", 3, lowest=True) == ["r5", "r3", "r7"]


def test_an_average_variant_and_the_order_check(data):
    picks.average(data, "avg", "ab", "ba")
    # By option name: ba lists its options in another order than ab.
    assert data.rows[1].probs["avg"] == pytest.approx({"keep": 0.4, "swap": 0.5, "skip": 0.1})
    assert data.rows[6].probs["avg"] == pytest.approx({"keep": 0.5, "swap": 0.075, "skip": 0.425})
    assert data.variants == ["ab", "ba", "avg"]
    # Same pick in both orders: r1, r3, r4, r5, r8. Changed: r2, r6, r7.
    assert picks.same_pick(data, "ab", "ba") == 5


REPORT = """\
rows 8: K 2, E 2, S 2, N 2
always 'keep': right 4

ab
  picks: keep 2, swap 4, skip 2
  cutoff 0.0: settled 8, right 5 (62%), wrong 3, default overruled 1, left 0
  cutoff 0.5: settled 7, right 4 (57%), wrong 3, default overruled 1, left 1
  cutoff 0.7: settled 5, right 2 (40%), wrong 3, default overruled 1, left 3
  cutoff 0.9: settled 2, right 1 (50%), wrong 1, default overruled 0, left 6
  calibration:
    [0.4, 0.5): rows 1, mean confidence 0.400, right 100%
    [0.5, 0.6): rows 1, mean confidence 0.550, right 100%
    [0.6, 0.7): rows 1, mean confidence 0.650, right 100%
    [0.7, 0.8): rows 2, mean confidence 0.700, right 0%
    [0.8, 0.9): rows 1, mean confidence 0.800, right 100%
    [0.9, 1.0]: rows 2, mean confidence 0.950, right 50%
    expected calibration error 0.4875

ba
  picks: keep 3, skip 3, swap 2
  cutoff 0.0: settled 8, right 6 (75%), wrong 2, default overruled 0, left 0
  cutoff 0.5: settled 8, right 6 (75%), wrong 2, default overruled 0, left 0
  cutoff 0.7: settled 4, right 4 (100%), wrong 0, default overruled 0, left 4
  cutoff 0.9: settled 1, right 1 (100%), wrong 0, default overruled 0, left 7
  calibration:
    [0.5, 0.6): rows 3, mean confidence 0.533, right 33%
    [0.6, 0.7): rows 1, mean confidence 0.600, right 100%
    [0.7, 0.8): rows 1, mean confidence 0.700, right 100%
    [0.8, 0.9): rows 2, mean confidence 0.800, right 100%
    [0.9, 1.0]: rows 1, mean confidence 1.000, right 100%
    expected calibration error 0.2125

avg
  picks: keep 2, swap 4, skip 2
  cutoff 0.0: settled 8, right 5 (62%), wrong 3, default overruled 1, left 0
  cutoff 0.5: settled 8, right 5 (62%), wrong 3, default overruled 1, left 0
  cutoff 0.7: settled 2, right 2 (100%), wrong 0, default overruled 0, left 6
  cutoff 0.9: settled 1, right 1 (100%), wrong 0, default overruled 0, left 7
  calibration:
    [0.5, 0.6): rows 5, mean confidence 0.520, right 60%
    [0.6, 0.7): rows 1, mean confidence 0.600, right 0%
    [0.8, 0.9): rows 1, mean confidence 0.800, right 100%
    [0.9, 1.0]: rows 1, mean confidence 1.000, right 100%
    expected calibration error 0.1500

same pick with options swapped (ab, ba): 5/8

review budget 3
  R1                   3 rows: K 1, K+E 2, N 1
  ab lowest P(keep)    3 rows: K 1, K+E 2, N 1
  ab highest P(swap)   3 rows: K 1, K+E 2, N 0
  ab highest P(skip)   3 rows: K 0, K+E 1, N 1
  ba lowest P(keep)    3 rows: K 0, K+E 1, N 2
  ba highest P(swap)   3 rows: K 0, K+E 2, N 0
  ba highest P(skip)   3 rows: K 0, K+E 1, N 2
  avg lowest P(keep)   3 rows: K 0, K+E 1, N 1
  avg highest P(swap)  3 rows: K 1, K+E 2, N 0
  avg highest P(skip)  3 rows: K 0, K+E 1, N 2
"""


def test_the_command_prints_the_report(capsys):
    code = main(["picks", str(PICKS), "--labels", str(LABELS), *ACCEPT_ARGS, "--default", "keep",
                 "--rule", f"R1={RULE}", "--average", "avg=ab,ba", "--order-pair", "ab,ba", "--tally", "K", "K+E", "N"])
    out = capsys.readouterr()
    assert (code, out.err) == (0, "")
    assert out.out == REPORT


def write(tmp_path, lines, labels="a x\nb y\n"):
    p, lab = tmp_path / "p.jsonl", tmp_path / "l.txt"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    lab.write_text(labels, encoding="utf-8")
    return p, lab


GOOD = '{"id": "a", "v": {"x": 0.6, "y": 0.4}}'


@pytest.mark.parametrize("lines, labels, message", [
    ([GOOD, '{"id": "b", "v": {"x": 0.6, "y": 0.4}}'], "a x\n", "row b: no label"),
    ([GOOD, '{"id": "b"}'], "a x\nb y\n", "row b: variant v is missing"),
    ([GOOD, '{"id": "b", "v": {"x": "0.6", "y": 0.4}}'], "a x\nb y\n", "row b: v: probability of x is not a number"),
    ([GOOD, '{"id": "b", "v": {"x": true, "y": 0.4}}'], "a x\nb y\n", "row b: v: probability of x is not a number"),
    ([GOOD, '{"id": "b", "v": {"x": NaN, "y": 0.4}}'], "a x\nb y\n", "row b: v: probability of x is not a number"),
    ([GOOD, '{"id": "b", "v": {"x": 1.5, "y": 0.4}}'], "a x\nb y\n", "row b: v: probability of x is not between 0 and 1"),
    ([GOOD, '{"id": "b", "v": {"x": 0.6}}'], "a x\nb y\n", "row b: v has options x, but other rows have x, y"),
    ([GOOD, '{"id": "b", "v": {"x": 0.6, "y": 0.4}}'], "a x\nb Z\n", "row b: label Z is not an option"),
    ([GOOD, GOOD], "a x\n", "row a: listed twice"),
    ([GOOD, "not json"], "a x\n", "line 2: not a JSON object with an id"),
])
def test_bad_input_exits_2_and_names_the_row(tmp_path, capsys, lines, labels, message):
    p, lab = write(tmp_path, lines, labels)
    assert main(["picks", str(p), "--labels", str(lab)]) == 2
    out = capsys.readouterr()
    assert message in out.err and out.out == ""


@pytest.mark.parametrize("args, message", [
    (["--default", "z"], "--default z is not an option of v"),
    (["--accept", "x=z"], "--accept x: z is not an option"),
    (["--average", "m=v,w"], "no variant w"),
    (["--order-pair", "v,w"], "no variant w"),
    (["--cutoffs", "0,high"], "--cutoffs"),
])
def test_bad_options_exit_2(tmp_path, capsys, args, message):
    p, lab = write(tmp_path, [GOOD], "a x\n")
    assert main(["picks", str(p), "--labels", str(lab), *args]) == 2
    assert message in capsys.readouterr().err


def test_a_labeled_row_without_a_pick_is_warned_about_and_left_out(tmp_path, capsys):
    p, lab = write(tmp_path, [GOOD])
    rule = tmp_path / "r.txt"
    rule.write_text("a\nb\n", encoding="utf-8")
    assert main(["picks", str(p), "--labels", str(lab), "--rule", f"R={rule}"]) == 0
    out = capsys.readouterr()
    assert out.err == "warning: 1 labeled row has no pick and is left out\n"
    assert out.out.startswith("rows 1: x 1\n")
    # The budget is the rule's rows that have a pick.
    assert "review budget 1\n" in out.out


def test_without_a_rule_or_a_budget_there_is_no_review_section(tmp_path, capsys):
    p, lab = write(tmp_path, [GOOD], "a x\n")
    assert main(["picks", str(p), "--labels", str(lab)]) == 0
    out = capsys.readouterr().out
    assert "review budget" not in out and "overruled" not in out and "always" not in out
