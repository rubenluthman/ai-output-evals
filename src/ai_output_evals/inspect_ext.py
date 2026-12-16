"""Inspect AI extension: the ``eval_cases`` task and the ``output_evals`` scorer.

Inspect loads this module through the ``inspect_ai`` entry point declared in pyproject.toml, so
``inspect eval ai_output_evals/eval_cases -T cases=... -T cmd=...`` works once the package is installed.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from subprocess import DEVNULL

import anyio
from inspect_ai import Task, task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.scorer import Score, Target, mean, scorer, stderr
from inspect_ai.solver import Generate, TaskState, solver

from . import guard
from .runner import build_argv, collect_output, load_case, provenance, select_cases
from .scorers import SCORERS, Output, score_all


async def run_program(argv: list[str], env: dict[str, str], timeout: float) -> tuple[int, str]:
    """Run the program with exactly ``env`` and return its exit code and the end of its stderr.

    Not Inspect's ``subprocess`` helper: it lays ``env`` over ``os.environ``, which would hand the program
    every key the guard removed (ADR-0001). A timeout cancels the run, and cancelling kills the process.
    """
    with anyio.fail_after(timeout):
        done = await anyio.run_process(argv, env=env, check=False, stdin=DEVNULL, stdout=DEVNULL)
    return done.returncode, done.stderr.decode("utf-8", "replace")[-500:]


@solver
def run_command(template: str, env: dict[str, str], ledger: guard.Ledger, provider: str, timeout: int = 300):
    async def solve(state: TaskState, generate: Generate) -> TaskState:
        folder = load_case(state.metadata["case_dir"])
        if not ledger.allow_next():
            state.metadata["skipped"] = "cost cap reached"
            state.completed = True
            return state
        try:
            with tempfile.TemporaryDirectory(prefix="ai-output-evals-") as d:
                out_dir = Path(d)
                run_env = {**env, "AI_OUTPUT_EVALS_CONDITION": state.metadata.get("condition", "")}
                argv = build_argv(template, folder.path, out_dir, state.epoch)
                start_error = None
                try:
                    code, err = await run_program(argv, run_env, timeout)
                except TimeoutError:  # a subclass of OSError, so it comes first
                    code, err = -1, "timed out"
                except OSError as e:
                    # The program never started (missing, not executable): an error row, like a non-zero exit,
                    # so the other cases still run.
                    code, err = -1, ""
                    start_error = f"cannot start {argv[0]!r}: {e.strerror or e}"
                collected = collect_output(out_dir)
        except BaseException:
            # The program may have spent money before it failed, so charge the estimate as for a run
            # that reports no tokens (ADR-0001).
            ledger.record(None)
            raise
        ledger.record(collected.meta)
        error = start_error or (collected.error if code == 0 else f"exit {code}: {err}")
        state.metadata["output"] = {
            "note": collected.output.note,
            "answers": collected.output.answers,
            "transcript": collected.output.transcript,
        }
        state.metadata["provenance"] = provenance(folder, collected.meta, template, provider)
        state.metadata["error"] = error
        return state

    return solve


@scorer(metrics=[{"*": [mean(), stderr()]}])
def output_evals():
    async def score(state: TaskState, target: Target) -> Score:
        if state.metadata.get("skipped") or state.metadata.get("error"):
            reason = state.metadata.get("skipped") or state.metadata["error"]
            return Score(value={}, explanation=reason, metadata={"error": reason, "provenance": state.metadata.get("provenance")})
        folder = load_case(state.metadata["case_dir"])
        raw = state.metadata["output"]
        results = score_all(folder.case, Output(raw["note"], raw["answers"], raw.get("transcript", "")))
        return Score(
            value={n: r.value for n, r in results.items() if r.value is not None},
            explanation="; ".join(f"{n}={r.value}" for n, r in results.items()),
            metadata={
                "versions": {n: r.version for n, r in results.items()},
                "details": {n: r.details for n, r in results.items()},
                "provenance": state.metadata["provenance"],
                "answer_key_sha256": folder.case.answer_key_sha256,
            },
        )

    return score


@task
def eval_cases(
    cases: str,
    cmd: str,
    condition: str = "",
    provider: str = "replay",
    model: str = "",
    max_cost: float = 0.0,
    est_output_tokens: int = 4000,
    timeout: int = 300,
    epochs: int = 1,
    held_out: bool = False,
) -> Task:
    folders, left_out = select_cases(cases, held_out)
    plan = None
    kind = guard.get_provider(provider).kind
    if kind != "paid" and max_cost:
        raise guard.GuardError(f"provider {provider!r} is {kind}, not paid; drop the cost cap and --paid")
    if kind == "paid":
        plan = guard.plan_paid(
            provider,
            model,
            max_cost,
            len(folders) * epochs,
            max(f.input_chars for f in folders) // 4 + 1000,
            est_output_tokens,
        )
    if plan is not None:
        guard.confirm(plan)  # typed at a terminal; no argument can skip it
    env = guard.build_env(guard.parent_env(), plan, confirmed=True, provider_name=provider)
    ledger = guard.Ledger(plan)
    samples = [
        Sample(id=f.id, input=f.id, target="", metadata={"case_dir": str(f.path), "condition": condition})
        for f in folders
    ]
    return Task(
        dataset=MemoryDataset(samples),
        solver=run_command(cmd, env, ledger, provider, timeout),
        scorer=output_evals(),
        epochs=epochs,
        metadata={
            "ai_output_evals_condition": condition,
            "ai_output_evals_held_out": held_out,
            "ai_output_evals_left_out": left_out,
        },
    )
