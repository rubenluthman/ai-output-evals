"""Kept outputs: `baseline --keep-outputs`, then `rescore` gives the scores of the original run."""

import json
import shutil
import sys
from pathlib import Path

import pytest

from ai_output_evals import __version__, cli
from ai_output_evals.compare import compare, make_baseline
from ai_output_evals.export import write_run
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
