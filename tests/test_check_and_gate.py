"""`check` loads cases and runs nothing; `scripts/consumers-gate` judges a release by scorer versions."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ai_output_evals import cli
from ai_output_evals.runner import load_case

import os

ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
GATE = Path(__file__).resolve().parent.parent / "scripts" / "consumers-gate"
SCORERS_SRC = 'SCORERS = (Scorer("terms", "@T", True, f), Scorer("grounding", "@G", True, f))\n'


def src(t="1", g="2"):
    return SCORERS_SRC.replace("@T", t).replace("@G", g)


def make_case(root, name, **extra):
    d = root / name
    d.mkdir(parents=True)
    (d / "case.json").write_text(json.dumps({"id": name, **extra}), encoding="utf-8")


def test_check_valid_cases(tmp_path, capsys):
    make_case(tmp_path, "a", terms=["alpha"])
    make_case(tmp_path, "b")
    assert cli.main(["check", str(tmp_path)]) == 0
    assert "2 of 2 cases valid" in capsys.readouterr().out


def test_check_names_the_invalid_case(tmp_path, capsys):
    make_case(tmp_path, "good")
    make_case(tmp_path, "bad", terms=["alpha", ""])
    assert cli.main(["check", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "invalid" in out and "bad" in out and "1 of 2 cases valid" in out


def test_check_missing_folder_and_empty_folder(tmp_path):
    assert cli.main(["check", str(tmp_path / "nope")]) == 2
    assert cli.main(["check", str(tmp_path)]) == 2


@pytest.mark.parametrize("extra, held", [({}, False), ({"held_out": None}, False), ({"held_out": False}, False), ({"held_out": True}, True)])
def test_held_out_loads(tmp_path, extra, held):
    make_case(tmp_path, "a", **extra)
    assert load_case(tmp_path / "a").held_out is held


@pytest.mark.parametrize("bad", ["yes", 1, 0, []])
def test_held_out_that_is_not_a_boolean_is_refused_naming_the_file(tmp_path, bad):
    make_case(tmp_path, "a", held_out=bad)
    with pytest.raises(ValueError, match=r"a/case\.json.*held_out"):
        load_case(tmp_path / "a")


def test_check_marks_and_counts_held_out_cases(tmp_path, capsys):
    make_case(tmp_path, "a")
    make_case(tmp_path, "b", held_out=True)
    assert cli.main(["check", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "ok       a\nok       b (held out)\n2 of 2 cases valid; 1 held out\n"


def test_check_output_without_held_out_cases_is_unchanged(tmp_path, capsys):
    make_case(tmp_path, "a")
    make_case(tmp_path, "b", held_out=False)
    assert cli.main(["check", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "ok       a\nok       b\n2 of 2 cases valid\n"


def git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, check=True, capture_output=True, env=ENV)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "pkg"
    (r / "src/ai_output_evals").mkdir(parents=True)
    git(r, "init", "-q")
    (r / "src/ai_output_evals/scorers.py").write_text(src())
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "one")
    git(r, "tag", "v1")
    (r / "src/ai_output_evals/scorers.py").write_text(src(g="3"))
    git(r, "commit", "-qam", "two")
    git(r, "tag", "v2")
    (r / "src/ai_output_evals/scorers.py").write_text(src().replace(', Scorer("grounding", "2", True, f)', ""))
    git(r, "commit", "-qam", "three")
    git(r, "tag", "v3")
    return r


def consumer(tmp_path, name, versions, baseline=True, outputs=None):
    d = tmp_path / name
    d.mkdir()
    if baseline:
        (d / "baseline.json").write_text(
            json.dumps({"schema": "ai-output-evals-baseline-1", "scorer_versions": versions,
                        **({"outputs": outputs} if outputs else {})})
        )
    return {"name": name, "path": str(d), "packages": {"ai-output-evals": {}}}


def gate(tmp_path, repo, tag, consumers):
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps({"format": 1, "consumers": consumers}))
    p = subprocess.run(
        [sys.executable, str(GATE), "--to", tag, "--pins", str(pins), "--baseline", "baseline.json", "--repo", str(repo)],
        capture_output=True, text=True,
    )
    return p.returncode, json.loads(p.stdout) if p.stdout.strip() else {}


def test_gate_go_when_versions_match(tmp_path, repo):
    code, out = gate(tmp_path, repo, "v1", [consumer(tmp_path, "c", {"terms": "1", "grounding": "2"})])
    assert code == 0 and out["c"]["decision"] == "go"


def test_gate_holds_on_changed_version(tmp_path, repo):
    code, out = gate(tmp_path, repo, "v2", [consumer(tmp_path, "c", {"terms": "1", "grounding": "2"})])
    assert code == 0
    assert out["c"] == {"decision": "hold", "reason": "scorer grounding changed from 2 to 3: rebuild the baseline"}


def test_gate_holds_on_scorer_removed(tmp_path, repo):
    code, out = gate(tmp_path, repo, "v3", [consumer(tmp_path, "c", {"terms": "1", "grounding": "2"})])
    assert out["c"]["decision"] == "hold" and "grounding" in out["c"]["reason"]


def test_gate_goes_when_a_scorer_was_added(tmp_path, repo):
    code, out = gate(tmp_path, repo, "v1", [consumer(tmp_path, "d", {"terms": "1"})])
    assert code == 0 and out["d"]["decision"] == "go"


def test_gate_reason_names_the_way_back(tmp_path, repo):
    kept = {"file": "baseline-outputs.json", "sha256": "0" * 64}
    code, out = gate(tmp_path, repo, "v2", [
        consumer(tmp_path, "with", {"terms": "1", "grounding": "2"}, outputs=kept),
        consumer(tmp_path, "without", {"terms": "1", "grounding": "2"}),
    ])
    assert out["with"]["reason"].endswith("rescore the kept outputs")
    assert out["without"]["reason"].endswith("rebuild the baseline")


def test_gate_holds_on_missing_baseline_and_skips_other_packages(tmp_path, repo):
    other = {"name": "x", "path": str(tmp_path), "packages": {"judarn": {}}}
    code, out = gate(tmp_path, repo, "v1", [consumer(tmp_path, "c", {}, baseline=False), other])
    assert code == 0 and set(out) == {"c"} and out["c"]["decision"] == "hold"


def test_gate_unknown_tag_holds_everyone(tmp_path, repo):
    code, out = gate(tmp_path, repo, "v9", [consumer(tmp_path, "c", {"terms": "1"})])
    assert code == 1 and out["c"]["decision"] == "hold"


def test_find_cases_refuses_an_id_used_by_two_folders(tmp_path):
    from ai_output_evals.runner import find_cases

    make_case(tmp_path, "a")
    make_case(tmp_path, "b", held_out=True)
    (tmp_path / "b" / "case.json").write_text(json.dumps({"id": "a", "held_out": True}), encoding="utf-8")
    with pytest.raises(ValueError) as e:
        find_cases(tmp_path)
    assert str(e.value) == f"case id 'a' is used by 2 folders: {tmp_path / 'a'}, {tmp_path / 'b'}"


def test_check_reports_an_id_used_by_two_folders(tmp_path, capsys):
    make_case(tmp_path, "a")
    make_case(tmp_path, "b")
    make_case(tmp_path, "c")
    (tmp_path / "c" / "case.json").write_text(json.dumps({"id": "a", "held_out": True}), encoding="utf-8")
    assert cli.main(["check", str(tmp_path)]) == 1
    assert capsys.readouterr().out == (
        "ok       a\n"
        "ok       b\n"
        "ok       a (held out)\n"
        f"duplicate a: {tmp_path / 'a'}, {tmp_path / 'c'}\n"
        "3 of 3 cases valid; 1 held out; 1 id used by more than one folder\n"
    )


@pytest.mark.parametrize("bad", [1, None, "", ["a"]], ids=["number", "null", "empty", "list"])
def test_an_id_that_is_not_a_name_is_invalid(tmp_path, capsys, bad):
    make_case(tmp_path, "good")
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "case.json").write_text(json.dumps({"id": bad}), encoding="utf-8")
    assert cli.main(["check", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert f"invalid  {tmp_path / 'bad'}: {tmp_path / 'bad'}/case.json: id must be a non-empty string\n" in out
    assert out.endswith("1 of 2 cases valid\n")
