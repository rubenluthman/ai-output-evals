"""Run the replay program over the Bergman examples through Inspect and check rows, provenance and the guard."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("inspect_ai")

from ai_output_evals import cli  # noqa: E402

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "bergman"
REPLAY = f"{sys.executable} -m ai_output_evals.replay {{case}} {{out}}"


def run_cli(tmp_path, *extra, cmd=REPLAY, cases=EXAMPLES):
    out = tmp_path / "run.json"
    code = cli.main(["run", str(cases), "--cmd", cmd, "--out", str(out), "--log-dir", str(tmp_path / "logs"), *extra])
    return code, (json.loads(out.read_text()) if out.exists() else None)


def test_one_row_per_case_condition_and_repeat(tmp_path):
    code, run = run_cli(tmp_path, "--repeats", "3", "--condition", "replay-a")
    assert code == 0
    rows = run["rows"]
    assert len(rows) == 6 * 3
    assert {r["condition"] for r in rows} == {"replay-a"}
    assert sorted({r["repeat"] for r in rows}) == [1, 2, 3]
    ref = [r for r in rows if r["case"] == "seventh-seal-en"][0]
    assert ref["scores"] == {
        "terms": 1.0, "grounding": 1.0, "unsupported": 0.0, "language": 1.0, "wer": 0.0, "questions": 1.0,
        "citations": 1.0, "structure_f1": 1.0, "structure_error": 0.0,
    }
    prov = ref["provenance"]
    assert prov["program"]["git_commit"] == "replay" and prov["provider"] == "replay"
    assert set(prov["input_sha256"]) == {"case.json", "transcript.txt", "slides.md", "reference.md"}
    assert all(len(h) == 64 for h in prov["input_sha256"].values())
    assert prov["scorer_versions"]["grounding"] == "5"


def test_planted_error_shows_in_scores_and_compare_flags_it(tmp_path):
    # Two repeats are the fewest that can say anything: with one, every changed score is "can't tell".
    code, good = run_cli(tmp_path / "good", "--repeats", "2")
    assert code == 0
    code, bad = run_cli(tmp_path / "bad", "--repeats", "2", cmd=REPLAY + " --variant wrong_year")
    assert code == 0
    from ai_output_evals.compare import compare, make_baseline

    report = compare(bad, make_baseline(good))
    assert not report.ok
    moved = {v.score: {c.case for c in v.cases if c.delta} for v in report.worse}
    assert "seventh-seal-en" in moved["grounding"] and "persona-sv" in moved["unsupported"]


def test_repeat_placeholder_is_the_repeat_number(tmp_path):
    prog = tmp_path / "prog.py"
    prog.write_text(
        "import json, sys\n"
        "out = sys.argv[2]\n"
        "json.dump({'note': 'repeat ' + (sys.argv[3] if len(sys.argv) > 3 else 'none'), 'answers': []},\n"
        "          open(out + '/output.json', 'w'))\n"
    )
    cases = tmp_path / "cases"
    _make_cases(cases, n=1)
    code, run = run_cli(tmp_path / "with", "--repeats", "3", cmd=f"{sys.executable} {prog} {{case}} {{out}} {{repeat}}", cases=cases)
    assert code == 0
    assert [(r["repeat"], r["output"]["note"]) for r in run["rows"]] == [(n, f"repeat {n}") for n in (1, 2, 3)]
    code, run = run_cli(tmp_path / "without", "--repeats", "2", cmd=f"{sys.executable} {prog} {{case}} {{out}}", cases=cases)
    assert code == 0 and [r["output"]["note"] for r in run["rows"]] == ["repeat none"] * 2


def test_keys_do_not_reach_the_program(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-must-not-leak")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-must-not-leak")
    spy = tmp_path / "spy.py"
    spy.write_text(
        "import json, os, sys\n"
        "out = sys.argv[2]\n"
        "os.makedirs(out, exist_ok=True)\n"
        "leaked = sorted(k for k in os.environ if 'KEY' in k or 'TOKEN' in k)\n"
        "json.dump({'note': 'leaked: ' + ','.join(leaked), 'answers': []}, open(out + '/output.json', 'w'))\n"
    )
    case = tmp_path / "case"
    case.mkdir()
    (case / "case.json").write_text(json.dumps({"id": "spy", "sources": ["s.txt"]}))
    (case / "s.txt").write_text("x")
    out = tmp_path / "run.json"
    code = cli.main(["run", str(case), "--cmd", f"{sys.executable} {spy} {{case}} {{out}}", "--out", str(out), "--log-dir", str(tmp_path / "l")])
    assert code == 0
    # What the program saw through Inspect, which runs it for `run`.
    assert json.loads(out.read_text())["rows"][0]["output"]["note"] == "leaked: "
    # And through the plain runner, with the same environment.
    from ai_output_evals import guard
    from ai_output_evals.runner import load_case, run_case_sync

    res = run_case_sync(f"{sys.executable} {spy} {{case}} {{out}}", load_case(case), guard.build_env(os.environ))
    assert res.collected.output.note == "leaked: "


def test_paid_run_refuses_without_cap_and_without_confirmation(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake")
    base = ["--paid", "anthropic", "--model", "claude-sonnet-5-5"]
    code, run = run_cli(tmp_path, *base)
    assert code == 3 and run is None
    assert "max-cost" in capsys.readouterr().err
    # With a cap but no terminal (pytest has no tty), confirmation is refused and nothing runs.
    code, run = run_cli(tmp_path, *base, "--max-cost", "1")
    assert code == 3 and run is None
    assert "terminal" in capsys.readouterr().err
    # Typing the wrong phrase is refused too.
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _="": "yes")
    code, run = run_cli(tmp_path, *base, "--max-cost", "1")
    assert code == 3 and run is None
    assert "did not match" in capsys.readouterr().err


def test_paid_run_with_exact_phrase_passes_only_that_key_and_stops_at_cap(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-other")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _="": "spend 0.01 on anthropic")
    spy = tmp_path / "spy.py"
    spy.write_text(
        "import json, os, sys\n"
        "out = sys.argv[2]\n"
        "os.makedirs(out, exist_ok=True)\n"
        "ok = os.environ.get('ANTHROPIC_API_KEY') == 'sk-ant-fake' and 'OPENAI_API_KEY' not in os.environ\n"
        "json.dump({'note': 'Ingmar Bergman.' if ok else 'wrong env', 'answers': [],\n"
        "  'meta': {'input_tokens': 4000, 'output_tokens': 400}}, open(out + '/output.json', 'w'))\n"
    )
    case_root = tmp_path / "cases"
    for i in range(6):
        c = case_root / f"c{i}"
        c.mkdir(parents=True)
        (c / "case.json").write_text(json.dumps({"id": f"c{i}", "sources": ["s.txt"]}))
        (c / "s.txt").write_text("Ingmar Bergman")
    out = tmp_path / "run.json"
    # sonnet-5-5: 4000 in + 400 out = $0.012 per run, above the $0.01 cap after the first run.
    code = cli.main([
        "run", str(case_root), "--cmd", f"{sys.executable} {spy} {{case}} {{out}}", "--paid", "anthropic",
        "--model", "claude-sonnet-5-5", "--max-cost", "0.01", "--est-output-tokens", "400",
        "--out", str(out), "--log-dir", str(tmp_path / "l"),
    ])
    run = json.loads(out.read_text())
    # This test failed once on a loaded machine and left no cause behind, so every assertion shows the rows.
    seen = (
        f"exit {code}; rows (case, error, note): "
        f"{[(r['case'], r['error'], (r['output'] or {}).get('note')) for r in run['rows']]}; "
        f"stderr: {capsys.readouterr().err[-2000:]!r}"
    )
    done = [r for r in run["rows"] if not r["error"]]
    skipped = [r for r in run["rows"] if r["error"] == "cost cap reached"]
    assert len(done) == 1 and len(skipped) == 5, seen  # paid runs go one at a time, so the cap stops the rest
    assert all(r["provenance"]["provider"] == "anthropic" for r in done), seen
    assert done[0]["output"]["note"] == "Ingmar Bergman.", seen  # the program saw only the anthropic key
    assert code == 1, seen  # skipped rows count as errors


def make_case(tmp_path, **fields):
    case = tmp_path / "case"
    case.mkdir()
    (case / "case.json").write_text(json.dumps({"id": "c", "sources": ["s.txt"], **fields}))
    (case / "s.txt").write_text("Ingmar Bergman")
    return case


@pytest.mark.parametrize("provider", ["local", "replay"])
def test_paid_flag_with_a_free_provider_is_refused(tmp_path, capsys, provider):
    code, run = run_cli(tmp_path, "--paid", provider)
    assert code == 3 and run is None
    assert "not paid" in capsys.readouterr().err


def test_direct_task_refuses_a_cost_cap_on_a_free_provider():
    from ai_output_evals import guard
    from ai_output_evals.inspect_ext import eval_cases

    with pytest.raises(guard.GuardError, match="not paid"):
        eval_cases(cases=str(EXAMPLES), cmd="x", provider="local", max_cost=1.0)


def test_null_fields_count_as_missing(tmp_path):
    case = make_case(tmp_path, language=None, terms=None, questions=None, sources=None)
    from ai_output_evals.runner import collect_output, load_case

    folder = load_case(case)
    assert folder.case.language == "en" and folder.case.terms == [] and folder.input_chars == 0
    out = tmp_path / "out"
    out.mkdir()
    (out / "output.json").write_text('{"note": null, "answers": null, "meta": null}')
    got = collect_output(out)
    assert got.output.note == "" and got.output.answers == [] and got.meta == {} and got.error is None


def test_score_command_accepts_null_note(tmp_path, capsys):
    case = make_case(tmp_path)
    f = tmp_path / "o.json"
    f.write_text('{"note": null, "answers": null}')
    assert cli.main(["score", str(case), str(f)]) == 0


def test_unsupported_language_names_the_case_file(tmp_path):
    from ai_output_evals.runner import load_case

    case = make_case(tmp_path, language="fr")
    with pytest.raises(ValueError, match=r"case/case\.json.*'fr'"):
        load_case(case)


def test_a_paid_run_that_crashes_is_charged_its_estimate(tmp_path, monkeypatch):
    from ai_output_evals import guard

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _="": "spend 0.01 on anthropic")

    async def crash(*args, **kwargs):
        raise RuntimeError("run cancelled mid-way")

    monkeypatch.setattr("ai_output_evals.inspect_ext.run_program", crash)
    charged = []
    record = guard.Ledger.record

    def spy(self, meta):
        cost = record(self, meta)
        charged.append((meta, cost))
        return cost

    monkeypatch.setattr(guard.Ledger, "record", spy)
    case_root = tmp_path / "cases"
    case_root.mkdir()
    make_case(case_root)
    try:
        cli.main([
            "run", str(case_root), "--cmd", REPLAY, "--paid", "anthropic", "--model", "claude-sonnet-5-5",
            "--max-cost", "0.01", "--est-output-tokens", "400", "--out", str(tmp_path / "run.json"),
            "--log-dir", str(tmp_path / "l"),
        ])
    except Exception:
        pass  # how Inspect surfaces the crash does not matter here, only what the ledger charged
    assert charged and charged[0][0] is None and charged[0][1] > 0


def _make_cases(root, n=2):
    for i in range(n):
        d = root / f"c{i}"
        d.mkdir(parents=True)
        (d / "case.json").write_text(json.dumps({"id": f"c{i}"}))


def _lock_program(tmp_path):
    """A program that fails if another copy holds the lock file, and holds it for a short time."""
    lock = tmp_path / "lock"
    prog = tmp_path / "locker.py"
    prog.write_text(
        "import os, sys, time, json\n"
        f"lock = {str(lock)!r}\n"
        "try:\n"
        "    fd = os.open(lock, os.O_CREAT | os.O_EXCL)\n"
        "except FileExistsError:\n"
        "    sys.exit(7)\n"
        "time.sleep(0.4)\n"
        "os.close(fd); os.remove(lock)\n"
        "out = sys.argv[2]\n"
        "open(os.path.join(out, 'output.json'), 'w').write(json.dumps({'note': '', 'answers': []}))\n"
    )
    return f"{sys.executable} {prog} {{case}} {{out}}"


def test_parallel_one_never_overlaps_runs(tmp_path):
    cases = tmp_path / "cases"
    _make_cases(cases)
    code, run = run_cli(tmp_path, "--parallel", "1", "--repeats", "2", cmd=_lock_program(tmp_path), cases=cases)
    assert len(run["rows"]) == 4
    assert [r["error"] for r in run["rows"] if r["error"]] == []
    assert code == 0


def test_without_parallel_the_lock_program_does_overlap(tmp_path):
    """Control: the check above can fail, so it proves something."""
    cases = tmp_path / "cases"
    _make_cases(cases)
    code, run = run_cli(tmp_path, "--repeats", "2", cmd=_lock_program(tmp_path), cases=cases)
    assert code == 1 and any("exit 7" in (r["error"] or "") for r in run["rows"])


def test_parallel_zero_is_refused(tmp_path, capsys):
    code, run = run_cli(tmp_path, "--parallel", "0")
    assert code == 3 and run is None
    assert "--parallel must be 1 or more" in capsys.readouterr().err


def test_paid_with_parallel_above_one_is_refused(tmp_path, capsys):
    code, run = run_cli(tmp_path, "--paid", "anthropic", "--model", "claude-sonnet-5-5", "--max-cost", "1", "--parallel", "2")
    assert code == 3 and run is None
    assert "one case at a time" in capsys.readouterr().err

def _case_with(tmp_path, extra):
    import json
    from ai_output_evals.runner import load_case

    d = tmp_path / "c"
    d.mkdir(exist_ok=True)
    (d / "case.json").write_text(json.dumps({"id": "c", **extra}))
    return load_case(d)


def test_fixed_lines_load_from_case_json(tmp_path):
    assert _case_with(tmp_path, {"fixed_lines": ["# A", "B"]}).case.fixed_lines == ["# A", "B"]
    assert _case_with(tmp_path, {"fixed_lines": None}).case.fixed_lines == []
    assert _case_with(tmp_path, {}).case.fixed_lines == []


def test_fixed_lines_that_is_not_a_list_is_refused_naming_the_file(tmp_path):
    import pytest

    for bad in ("Summary", {"a": 1}, 3, ["ok", 4]):
        with pytest.raises(ValueError, match=r"c/case\.json.*fixed_lines"):
            _case_with(tmp_path, {"fixed_lines": bad})


def _held_out_cases(root, ids, held=()):
    """Copies of one bundled example, with new ids; those in ``held`` are marked held out."""
    for i in ids:
        shutil.copytree(EXAMPLES / "persona-en", root / i)
        data = json.loads((root / i / "case.json").read_text(encoding="utf-8"))
        data["id"] = i
        if i in held:
            data["held_out"] = True
        (root / i / "case.json").write_text(json.dumps(data), encoding="utf-8")


def test_a_run_leaves_held_out_cases_out(tmp_path, capsys):
    _held_out_cases(tmp_path / "cases", ["b", "a", "z"], held=["z"])
    code, run = run_cli(tmp_path, cases=tmp_path / "cases")
    assert code == 0
    assert [r["case"] for r in run["rows"]] == ["a", "b"]
    assert run["held_out"] is False and run["left_out"] == ["z"]
    assert capsys.readouterr().out.endswith("; 0 with errors; 1 held-out case left out\n")


def test_a_held_out_run_covers_only_the_held_out_cases(tmp_path, capsys):
    _held_out_cases(tmp_path / "cases", ["b", "a", "z"], held=["z"])
    code, run = run_cli(tmp_path, "--held-out", cases=tmp_path / "cases")
    assert code == 0
    assert [r["case"] for r in run["rows"]] == ["z"]
    assert run["held_out"] is True and run["left_out"] == ["a", "b"]
    assert capsys.readouterr().out.endswith("; 0 with errors\n")


def test_a_run_without_held_out_cases_says_nothing_about_them(tmp_path, capsys):
    _held_out_cases(tmp_path / "cases", ["a"])
    code, run = run_cli(tmp_path, cases=tmp_path / "cases")
    assert code == 0 and run["held_out"] is False and run["left_out"] == []
    assert capsys.readouterr().out.endswith("; 0 with errors\n")


def test_a_run_with_no_case_in_the_chosen_set_exits_2(tmp_path, capsys):
    only_held = tmp_path / "held"
    _held_out_cases(only_held, ["a", "b"], held=["a", "b"])
    code, run = run_cli(tmp_path, cases=only_held)
    assert code == 2 and run is None
    assert f"cannot run: no everyday cases under {only_held}: all 2 are held out; pass --held-out\n" == capsys.readouterr().err
    everyday = tmp_path / "everyday"
    _held_out_cases(everyday, ["a"])
    code, run = run_cli(tmp_path, "--held-out", cases=everyday)
    assert code == 2 and run is None
    assert capsys.readouterr().err == f"cannot run: no held-out cases under {everyday}\n"


def test_a_single_held_out_case_folder_needs_the_flag(tmp_path, capsys):
    _held_out_cases(tmp_path, ["a"], held=["a"])
    code, run = run_cli(tmp_path, cases=tmp_path / "a")
    assert code == 2 and run is None
    assert "pass --held-out" in capsys.readouterr().err
    code, run = run_cli(tmp_path, "--held-out", cases=tmp_path / "a")
    assert code == 0 and [r["case"] for r in run["rows"]] == ["a"] and run["left_out"] == []


def test_the_inspect_task_filters_the_same_way(tmp_path):
    from ai_output_evals.inspect_ext import eval_cases

    _held_out_cases(tmp_path / "cases", ["a", "z"], held=["z"])
    cases = str(tmp_path / "cases")
    assert [s.id for s in eval_cases(cases=cases, cmd=REPLAY).dataset] == ["a"]
    assert [s.id for s in eval_cases(cases=cases, cmd=REPLAY, held_out=True).dataset] == ["z"]
    with pytest.raises(ValueError, match="pass --held-out"):
        eval_cases(cases=str(tmp_path / "cases" / "z"), cmd=REPLAY)


def test_a_program_that_cannot_start_is_an_error_row(tmp_path, capsys):
    _make_cases(tmp_path / "cases", n=2)
    code, run = run_cli(tmp_path, cmd="no-such-program-ai-output-evals {case} {out}", cases=tmp_path / "cases")
    assert code == 1
    assert [r["case"] for r in run["rows"]] == ["c0", "c1"]
    for r in run["rows"]:
        assert r["error"] == "cannot start 'no-such-program-ai-output-evals': No such file or directory"
        assert r["scores"] == {}
    assert capsys.readouterr().out.endswith("; 2 with errors\n")


def test_a_run_stopped_by_an_error_still_has_a_row_per_case(tmp_path, monkeypatch, capsys):
    async def crash(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("ai_output_evals.inspect_ext.run_program", crash)
    _make_cases(tmp_path / "cases", n=3)
    code, run = run_cli(tmp_path, "--parallel", "1", "--repeats", "2", cases=tmp_path / "cases")
    assert code == 1
    rows = run["rows"]
    assert [(r["case"], r["repeat"]) for r in rows] == [(f"c{i}", e) for i in range(3) for e in (1, 2)]
    assert all(r["error"] for r in rows)
    assert any("boom" in r["error"] for r in rows)
    assert any(r["error"] == "not run: the run stopped after an error" for r in rows)
    err = capsys.readouterr().err
    assert "run stopped early: " in err and "boom" in err


def test_not_run_rows_carry_a_null_answer_key_hash(tmp_path, monkeypatch):
    async def crash(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("ai_output_evals.inspect_ext.run_program", crash)
    _make_cases(tmp_path / "cases", n=3)
    _, run = run_cli(tmp_path, "--parallel", "1", cases=tmp_path / "cases")
    unrun = [r for r in run["rows"] if r["error"] == "not run: the run stopped after an error"]
    assert unrun and all("answer_key_sha256" in r and r["answer_key_sha256"] is None for r in unrun)


@pytest.mark.parametrize("held", [(), ("b",)], ids=["same set", "across sets"])
def test_a_run_refuses_an_id_used_by_two_folders(tmp_path, capsys, held):
    _held_out_cases(tmp_path / "cases", ["a", "b"], held=held)
    data = json.loads((tmp_path / "cases" / "b" / "case.json").read_text(encoding="utf-8"))
    data["id"] = "a"
    (tmp_path / "cases" / "b" / "case.json").write_text(json.dumps(data), encoding="utf-8")
    code, run = run_cli(tmp_path, cases=tmp_path / "cases")
    assert code == 2 and run is None
    assert capsys.readouterr().err.startswith("cannot run: case id 'a' is used by 2 folders: ")


def test_a_program_past_its_timeout_is_stopped_and_is_an_error_row(tmp_path):
    import time

    _make_cases(tmp_path / "cases", n=1)
    sleeper = f"{sys.executable} -c 'import time; time.sleep(60)' {{case}} {{out}}"
    t0 = time.monotonic()
    code, run = run_cli(tmp_path, "--timeout", "1", cmd=sleeper, cases=tmp_path / "cases")
    assert time.monotonic() - t0 < 30
    assert code == 1 and run["rows"][0]["error"] == "exit -1: timed out"
