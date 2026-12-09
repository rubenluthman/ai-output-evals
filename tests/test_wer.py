"""Word error rate: hand-worked values, the skip rule, and the refusal when jiwer is missing."""

import importlib.util
import json

import pytest

from ai_output_evals import cli, replay, runner
from ai_output_evals.scorers import SCORERS, Case, Output

REF = "the quick brown fox jumps over the lazy dog"  # nine words


def wer(transcript, reference=REF):
    return SCORERS["wer"](Case(reference_transcript=reference), Output(transcript=transcript))


def test_wer_is_lower_better_version_2():
    assert SCORERS["wer"].version == "2" and not SCORERS["wer"].higher_is_better


def test_identical_text_scores_zero():
    r = wer(REF)
    assert r.value == 0.0 and r.details["reference_words"] == 9


def test_substitution():
    r = wer("the quick brown cat jumps over the lazy dog")
    assert r.value == pytest.approx(1 / 9)
    assert (r.details["substitutions"], r.details["deletions"], r.details["insertions"]) == (1, 0, 0)


def test_deletion():
    r = wer("the quick brown fox jumps over the dog")
    assert r.value == pytest.approx(1 / 9)
    assert (r.details["substitutions"], r.details["deletions"], r.details["insertions"]) == (0, 1, 0)


def test_insertion_and_value_above_one():
    r = wer("the quick brown fox jumps over the very lazy dog")
    assert r.value == pytest.approx(1 / 9) and r.details["insertions"] == 1
    assert wer("a b c d e f", reference="x").value == 6.0


def test_empty_transcript_scores_one_not_skipped():
    r = wer("")
    assert r.value == 1.0 and r.details["deletions"] == 9


def test_case_and_punctuation_are_ignored():
    assert wer("The QUICK brown fox, jumps over the lazy dog!").value == 0.0


def test_curly_apostrophe_in_the_transcript_matches_a_straight_one():
    assert wer("O’Neill wrote it", reference="O'Neill wrote it").value == 0.0


def test_no_reference_is_skipped():
    r = SCORERS["wer"](Case(), Output(transcript="anything"))
    assert r.value is None and "skipped" in r.details


def test_digits_do_not_match_number_words():
    assert wer("it costs 5", reference="it costs five").value == pytest.approx(1 / 3)


def write_case(tmp_path, **extra):
    (tmp_path / "t.txt").write_text(REF, encoding="utf-8")
    (tmp_path / "case.json").write_text(json.dumps({"id": "c", **extra}), encoding="utf-8")
    return tmp_path


def test_load_case_reads_and_hashes_transcript_and_recordings(tmp_path):
    (tmp_path / "a.wav").write_bytes(b"audio")
    folder = runner.load_case(write_case(tmp_path, reference_transcript="t.txt", recordings=["a.wav"]))
    assert folder.case.reference_transcript == REF
    assert {"t.txt", "a.wav"} <= set(folder.input_sha256)


def test_recordings_must_be_a_list_of_names(tmp_path):
    with pytest.raises(ValueError, match="recordings"):
        runner.load_case(write_case(tmp_path, recordings="a.wav"))


def test_missing_jiwer_refuses_the_case_and_check_reports_it(tmp_path, monkeypatch, capsys):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda n, *a: None if n == "jiwer" else real(n, *a))
    write_case(tmp_path, reference_transcript="t.txt")
    with pytest.raises(ValueError, match=r"ai-output-evals\[speech\]"):
        runner.load_case(tmp_path)
    assert cli.main(["check", str(tmp_path)]) == 1
    assert "invalid" in capsys.readouterr().out



def test_missing_jiwer_makes_run_and_score_say_why_in_one_line(tmp_path, monkeypatch, capsys):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda n, *a: None if n == "jiwer" else real(n, *a))
    write_case(tmp_path, reference_transcript="t.txt")
    (tmp_path / "output.json").write_text(json.dumps({"note": "n"}), encoding="utf-8")
    assert cli.main(["score", str(tmp_path), str(tmp_path / "output.json")]) == 2
    err = capsys.readouterr().err
    assert err.startswith("cannot score: ") and "ai-output-evals[speech]" in err and "Traceback" not in err
    assert cli.main(["run", str(tmp_path), "--cmd", "true {case} {out}", "--out", str(tmp_path / "run.json")]) == 2
    err = capsys.readouterr().err
    assert err.startswith("cannot run: ") and "ai-output-evals[speech]" in err
    assert not (tmp_path / "run.json").exists()


def test_the_runner_extra_brings_jiwer_so_the_bundled_examples_load():
    import tomllib
    from pathlib import Path

    meta = tomllib.loads((Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8"))
    assert any(d.startswith("jiwer") for d in meta["project"]["optional-dependencies"]["inspect"])

def test_transcript_travels_through_output_json_and_replay(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "output.json").write_text(json.dumps({"note": "n", "transcript": "hello"}), encoding="utf-8")
    assert runner.collect_output(out).output.transcript == "hello"
    case = write_case(tmp_path / "case", reference_transcript="t.txt") if (tmp_path / "case").mkdir() is None else None
    (case / "reference.md").write_text("note", encoding="utf-8")
    data = json.loads((case / "case.json").read_text())
    data["reference"] = "reference.md"
    (case / "case.json").write_text(json.dumps(data), encoding="utf-8")
    assert replay.build_output(case, "reference")["transcript"] == REF
