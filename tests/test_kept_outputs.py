"""Kept outputs: `baseline --keep-outputs`, then `rescore` gives the scores of the original run."""

import json
import shutil
import sys
from pathlib import Path

import pytest

from ai_output_evals import __version__, cli
from ai_output_evals.compare import compare, make_baseline
from ai_output_evals.export import write_run
from ai_output_evals.outputs import make_outputs
from ai_output_evals.replay import build_output
from ai_output_evals.runner import find_cases, provenance
from ai_output_evals.scorers import Output, score_all

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "bergman"


def original_rows(cases, with_output=True):
    rows = []
    for f in find_cases(cases):
        for repeat, variant in ((1, "reference"), (2, "reference")):
            raw = build_output(f.path, variant)
            results = score_all(f.case, Output(raw["note"], raw["answers"], raw["transcript"]))
            row = {
                "case": f.id, "condition": "c", "repeat": repeat,
                "scores": {n: r.value for n, r in results.items() if r.value is not None},
                "versions": {n: r.version for n, r in results.items()},
                "details": {n: r.details for n, r in results.items()},
                "provenance": provenance(f, {"prompt_hash": "p1"}, "replay", "replay"),
                "error": None,
            }
            if with_output:
                row["output"] = {"note": raw["note"], "answers": raw["answers"], "transcript": raw["transcript"]}
            rows.append(row)
    return rows


@pytest.fixture
def kept(tmp_path):
    run = write_run(original_rows(EXAMPLES), tmp_path / "run.json")
    code = cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(tmp_path / "baseline.json"),
                     "--keep-outputs", str(tmp_path / "outputs.json")])
    assert code == 0
    return tmp_path, run


def test_baseline_without_the_flag_writes_no_outputs(tmp_path):
    write_run(original_rows(EXAMPLES), tmp_path / "run.json")
    assert cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(tmp_path / "b.json")]) == 0
    assert {p.name for p in tmp_path.iterdir()} == {"run.json", "b.json"}
    assert "outputs" not in json.loads((tmp_path / "b.json").read_text())


def test_rescored_baseline_holds_each_repeats_value(kept):
    tmp, _ = kept
    assert cli.main(["rescore", str(tmp / "outputs.json"), "--cases", str(EXAMPLES), "--out", str(tmp / "again.json")]) == 0
    again = json.loads((tmp / "again.json").read_text())
    for e in make_baseline(again)["entries"]:
        rows = [r for r in again["rows"] if (r["condition"], r["case"]) == (e["condition"], e["case"])]
        assert e["values"] == [r["scores"][e["score"]] for r in rows] and len(e["values"]) == 2


def test_baseline_records_name_and_hash(kept):
    tmp, _ = kept
    import hashlib

    base = json.loads((tmp / "baseline.json").read_text())
    data = (tmp / "outputs.json").read_bytes()
    assert base["outputs"] == {"file": "outputs.json", "sha256": hashlib.sha256(data).hexdigest()}
    out = json.loads(data)
    assert out["schema"] == "ai-output-evals-outputs-1" and len(out["entries"]) == 12
    e = out["entries"][0]
    assert set(e) == {"condition", "case", "repeat", "output", "provenance"}
    assert "input_sha256" in e["provenance"] and e["provenance"]["program"]["prompt_hash"] == "p1"


def test_round_trip_gives_the_same_scores(kept):
    tmp, run = kept
    code = cli.main(["rescore", str(tmp / "outputs.json"), "--cases", str(EXAMPLES), "--out", str(tmp / "again.json"),
                     "--baseline", str(tmp / "baseline.json")])
    assert code == 0
    again = json.loads((tmp / "again.json").read_text())
    key = lambda r: (r["condition"], r["case"], r["repeat"])
    assert [(key(r), r["scores"]) for r in again["rows"]] == [(key(r), r["scores"]) for r in run["rows"]]
    assert again["rows"][0]["provenance"] == run["rows"][0]["provenance"]
    assert {r["rescored_with"] for r in again["rows"]} == {__version__}
    assert again["scorer_versions"] == run["scorer_versions"]
    # an ordinary run file: baseline accepts it and compare finds nothing changed
    base = make_baseline(again)
    assert compare(again, base).ok and compare(run, base).ok


def test_rescore_refuses_a_changed_case(kept, tmp_path_factory):
    tmp, _ = kept
    cases = tmp_path_factory.mktemp("cases") / "bergman"
    shutil.copytree(EXAMPLES, cases)
    first = sorted(cases.rglob("case.json"))[0]
    first.write_text(first.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert cli.main(["rescore", str(tmp / "outputs.json"), "--cases", str(cases), "--out", str(tmp / "x.json")]) == 2
    assert not (tmp / "x.json").exists()


def test_rescore_refuses_a_changed_outputs_file_only_with_a_baseline(kept):
    tmp, _ = kept
    path = tmp / "outputs.json"
    data = json.loads(path.read_text())
    data["entries"][0]["output"]["note"] += " extra"
    path.write_text(json.dumps(data))
    args = ["rescore", str(path), "--cases", str(EXAMPLES), "--out", str(tmp / "x.json")]
    assert cli.main([*args, "--baseline", str(tmp / "baseline.json")]) == 2
    assert not (tmp / "x.json").exists()
    assert cli.main(args) == 0


def test_rescore_refuses_a_baseline_without_outputs(tmp_path):
    write_run(original_rows(EXAMPLES), tmp_path / "run.json")
    cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(tmp_path / "b.json"), "--keep-outputs", str(tmp_path / "o.json")])
    plain = tmp_path / "plain.json"
    cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(plain)])
    assert cli.main(["rescore", str(tmp_path / "o.json"), "--cases", str(EXAMPLES), "--out", str(tmp_path / "x.json"), "--baseline", str(plain)]) == 2


def test_old_run_file_without_output_still_makes_a_baseline_and_compares(tmp_path):
    write_run(original_rows(EXAMPLES, with_output=False), tmp_path / "run.json")
    assert cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(tmp_path / "b.json")]) == 0
    assert cli.main(["compare", str(tmp_path / "run.json"), str(tmp_path / "b.json")]) == 0
    # keeping outputs from such a run is refused, with the reason
    assert cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(tmp_path / "b2.json"), "--keep-outputs", str(tmp_path / "o.json")]) == 2
    assert not (tmp_path / "o.json").exists() and not (tmp_path / "b2.json").exists()


def test_inspect_run_rows_carry_the_output(tmp_path):
    pytest.importorskip("inspect_ai")
    out = tmp_path / "run.json"
    code = cli.main(["run", str(EXAMPLES), "--cmd", f"{sys.executable} -m ai_output_evals.replay {{case}} {{out}}",
                     "--out", str(out), "--log-dir", str(tmp_path / "logs")])
    assert code == 0
    rows = json.loads(out.read_text())["rows"]
    assert all(set(r["output"]) == {"note", "answers", "transcript"} for r in rows)
    assert cli.main(["baseline", str(out), "-o", str(tmp_path / "b.json"), "--keep-outputs", str(tmp_path / "o.json")]) == 0


def copy_examples(root, **sets):
    """The examples with ``held_out: true`` written into the cases named in ``held``."""
    cases = root / "bergman"
    shutil.copytree(EXAMPLES, cases)
    for name in sets.get("held", []):
        f = cases / name / "case.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**data, "held_out": True}), encoding="utf-8")
    return cases


def test_outputs_and_baseline_copy_the_set(tmp_path):
    for held_out in (False, True):
        d = tmp_path / str(held_out)
        d.mkdir()
        write_run(original_rows(EXAMPLES), d / "run.json", held_out=held_out)
        assert cli.main(["baseline", str(d / "run.json"), "-o", str(d / "b.json"), "--keep-outputs", str(d / "o.json")]) == 0
        assert json.loads((d / "o.json").read_text())["held_out"] is held_out
        assert json.loads((d / "b.json").read_text())["held_out"] is held_out
    old = json.loads((tmp_path / "False" / "run.json").read_text())
    del old["held_out"]
    assert make_outputs(old)["held_out"] is False


def test_rescore_leaves_out_a_case_that_moved_to_the_other_set(kept, tmp_path_factory, capsys):
    tmp, run = kept
    cases = copy_examples(tmp_path_factory.mktemp("cases"), held=["persona-en"])
    capsys.readouterr()
    assert cli.main(["rescore", str(tmp / "outputs.json"), "--cases", str(cases), "--out", str(tmp / "again.json")]) == 0
    got = capsys.readouterr()
    assert got.err == "warning: persona-en is in the held-out set now; its kept outputs are left out\n"
    assert got.out.startswith("10 rows rescored")
    again = json.loads((tmp / "again.json").read_text())
    assert again["held_out"] is False and again["left_out"] == ["persona-en"]
    key = lambda r: (r["condition"], r["case"], r["repeat"])
    assert [(key(r), r["scores"]) for r in again["rows"]] == [
        (key(r), r["scores"]) for r in run["rows"] if r["case"] != "persona-en"
    ]
    report = compare(again, json.loads((tmp / "baseline.json").read_text()))
    assert report.ok and {c.case for c in report.changes if c.status == "moved"} == {"persona-en"}


def test_rescore_of_a_held_out_file_keeps_its_set(tmp_path, capsys):
    cases = copy_examples(tmp_path, held=["persona-en", "persona-sv"])
    rows = [r for r in original_rows(cases) if r["case"].startswith("persona")]
    write_run(rows, tmp_path / "run.json", held_out=True)
    assert cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(tmp_path / "b.json"), "--keep-outputs", str(tmp_path / "o.json")]) == 0
    # persona-sv moves back to the everyday set
    shutil.copy(EXAMPLES / "persona-sv" / "case.json", cases / "persona-sv" / "case.json")
    capsys.readouterr()
    assert cli.main(["rescore", str(tmp_path / "o.json"), "--cases", str(cases), "--out", str(tmp_path / "again.json")]) == 0
    assert "persona-sv is in the everyday set now" in capsys.readouterr().err
    again = json.loads((tmp_path / "again.json").read_text())
    assert again["held_out"] is True and again["left_out"] == ["persona-sv"]
    assert {r["case"] for r in again["rows"]} == {"persona-en"}


def test_rescore_refuses_when_every_kept_output_has_moved(tmp_path, capsys):
    cases = copy_examples(tmp_path, held=["persona-en", "persona-sv"])
    rows = [r for r in original_rows(cases) if r["case"].startswith("persona")]
    write_run(rows, tmp_path / "run.json", held_out=True)
    assert cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(tmp_path / "b.json"), "--keep-outputs", str(tmp_path / "o.json")]) == 0
    for case in ("persona-en", "persona-sv"):
        shutil.copy(EXAMPLES / case / "case.json", cases / case / "case.json")
    capsys.readouterr()
    assert cli.main(["rescore", str(tmp_path / "o.json"), "--cases", str(cases), "--out", str(tmp_path / "again.json")]) == 2
    assert "cannot rescore: every kept output is in the everyday set now" in capsys.readouterr().err
    assert not (tmp_path / "again.json").exists()


def test_rescore_still_refuses_a_changed_case_in_its_set(kept, tmp_path_factory, capsys):
    tmp, _ = kept
    cases = copy_examples(tmp_path_factory.mktemp("cases"), held=["persona-en"])
    f = cases / "persona-sv" / "case.json"
    f.write_text(f.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert cli.main(["rescore", str(tmp / "outputs.json"), "--cases", str(cases), "--out", str(tmp / "x.json")]) == 2
    assert "persona-sv repeat 1: the case changed" in capsys.readouterr().err
    assert not (tmp / "x.json").exists()


def test_rescore_refuses_an_id_used_by_two_folders(kept, capsys):
    tmp_path, _ = kept
    cases = tmp_path / "cases"
    shutil.copytree(EXAMPLES, cases)
    shutil.copytree(EXAMPLES / "persona-en", cases / "persona-en-copy")
    code = cli.main(["rescore", str(tmp_path / "outputs.json"), "--cases", str(cases), "--out", str(tmp_path / "r.json")])
    assert code == 2
    assert capsys.readouterr().err.startswith("cannot rescore: case id 'persona-en' is used by 2 folders: ")
    assert not (tmp_path / "r.json").exists()


@pytest.mark.parametrize("keep", [False, True])
def test_baseline_refuses_a_run_of_only_errors_and_keeps_the_old_file(tmp_path, keep):
    rows = original_rows(EXAMPLES)
    for r in rows:
        r.update(scores={}, details={}, error="cannot start 'x': No such file or directory")
    write_run(rows, tmp_path / "run.json")
    (tmp_path / "b.json").write_text("old")
    extra = ["--keep-outputs", str(tmp_path / "outputs.json")] if keep else []
    code = cli.main(["baseline", str(tmp_path / "run.json"), "-o", str(tmp_path / "b.json"), *extra])
    assert code == 2
    assert (tmp_path / "b.json").read_text() == "old"
    assert not (tmp_path / "outputs.json").exists()


def test_rescore_applies_a_key_added_after_the_outputs_were_kept(kept, tmp_path_factory):
    tmp, run = kept
    cases = tmp_path_factory.mktemp("cases") / "bergman"
    shutil.copytree(EXAMPLES, cases)
    for k in cases.rglob("answer_key.json"):
        k.unlink()
    # keep outputs from a keyless copy, then add a wrong key
    rows = original_rows(cases)
    write_run(rows, tmp / "run2.json")
    assert cli.main(["baseline", str(tmp / "run2.json"), "-o", str(tmp / "b2.json"), "--keep-outputs", str(tmp / "o2.json")]) == 0
    target = cases / "persona-en"
    (target / "answer_key.json").write_text(json.dumps({"q1": ["Nobody Atall"]}), encoding="utf-8")
    code = cli.main(["rescore", str(tmp / "o2.json"), "--cases", str(cases), "--out", str(tmp / "r2.json"),
                     "--baseline", str(tmp / "b2.json")])
    assert code == 0
    again = json.loads((tmp / "r2.json").read_text())
    by = {(r["case"], r["repeat"]): r for r in again["rows"]}
    assert by[("persona-en", 1)]["scores"]["questions"] == 0.5
    assert by[("persona-sv", 1)]["scores"]["questions"] == 1.0


def test_rescored_rows_carry_the_answer_key_hash(kept, tmp_path_factory):
    import hashlib

    tmp, _ = kept
    code = cli.main(["rescore", str(tmp / "outputs.json"), "--cases", str(EXAMPLES), "--out", str(tmp / "k.json")])
    assert code == 0
    rows = json.loads((tmp / "k.json").read_text())["rows"]
    want = hashlib.sha256((EXAMPLES / "persona-en" / "answer_key.json").read_bytes()).hexdigest()
    assert all(len(r["answer_key_sha256"]) == 64 for r in rows)
    assert {r["answer_key_sha256"] for r in rows if r["case"] == "persona-en"} == {want}
    bare = tmp_path_factory.mktemp("c") / "x"
    shutil.copytree(EXAMPLES, bare)
    for k in bare.rglob("answer_key.json"):
        k.unlink()
    write_run(original_rows(bare), tmp / "r2.json")
    cli.main(["baseline", str(tmp / "r2.json"), "-o", str(tmp / "b2.json"), "--keep-outputs", str(tmp / "o2.json")])
    cli.main(["rescore", str(tmp / "o2.json"), "--cases", str(bare), "--out", str(tmp / "k2.json")])
    assert all(r["answer_key_sha256"] is None for r in json.loads((tmp / "k2.json").read_text())["rows"])


def test_inspect_run_rows_carry_the_answer_key_hash(tmp_path):
    pytest.importorskip("inspect_ai")
    out = tmp_path / "run.json"
    code = cli.main(["run", str(EXAMPLES), "--cmd", f"{sys.executable} -m ai_output_evals.replay {{case}} {{out}}",
                     "--out", str(out), "--log-dir", str(tmp_path / "logs")])
    assert code == 0
    rows = json.loads(out.read_text())["rows"]
    assert all(len(r["answer_key_sha256"]) == 64 for r in rows)
