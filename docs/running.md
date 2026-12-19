# Running and comparing

What a program under test must write, what a run produces, how to compare runs over time, and how paid runs are guarded.

## Program contract

The program is any command. `{case}` becomes the case folder, `{out}` an empty output folder and, where the command holds it, `{repeat}` the repeat number, from 1. The program must write `{out}/output.json`:

```json
{
  "note": "# Title\n\n- A point. [slide 2]\n",
  "transcript": "Plain text from a speech engine.",
  "answers": [
    {"id": "q1", "answer": "Bibi Andersson plays Alma."},
    {"id": "q2", "answer": "", "open": true}
  ],
  "meta": {
    "git_commit": "abc1234",
    "model": "model-id",
    "prompt_hash": "sha256 of the prompt template",
    "seed": 7,
    "temperature": 0.2,
    "input_tokens": 1800,
    "output_tokens": 420,
    "thinking_tokens": 0
  }
}
```

`note` is Markdown. `transcript` is plain text, for a speech engine; it is optional, and a missing one scores 1.0 on `wer` when the case has a reference transcript. Citations look like `[slide 3]`, `[slides 2-4]`, `[bild 2]` or `[p. 5]`. An answer counts as answered when its text is not empty and `open` is not true. Every `meta` key is optional; what the program reports is stored on each row, and the token counts feed the money guard. `thinking_tokens` is for a provider whose usage report counts a model's thinking apart from its answer while it bills both as output; the guard charges it at the output price. Leave it out when `output_tokens` already counts the thinking. The program exits with status 0; any other status is recorded as an error for that row. The program must not read `answer_key.json`.

## Output

`ai-output-evals run` writes `run.json`: one row per case, condition and repeat, with `scores`, `versions`, `details` (what each scorer found, for reading), `provenance`, `error` and `output` (the program's `note`, `answers` and `transcript`; a run file from before 0.4.2 has no `output`, and still makes a baseline and compares). Inspect's own log goes to `logs/`, or to the folder `--log-dir` names; with `pandas` installed, Inspect's `samples_df` reads it too. Use `--repeats N` for repeats (a program that would otherwise write the same output each time can take its seed from `{repeat}`) and `--condition NAME` to label a setup so several setups share one file.

A program that cannot start (not found, not executable) gives each of its rows the error `cannot start '<program>': <reason>`. If anything else stops the run part way, every case and repeat that never ran still gets a row, with the error `not run: the run stopped after an error`, and `run` prints `run stopped early: <reason>`. `run` exits 1 when any row has an error, so `baseline` leaves those rows out with a warning. `baseline` refuses a run where every row has an error and exits 2, leaving any earlier baseline in place, because an empty baseline would pass every later run.

The run file also says which set it holds (`held_out`) and lists the ids of the cases left out because they are in the other set (`left_out`); see [Held-out cases](cases.md#held-out-cases).

`ai-output-evals baseline` also keeps each case's program `prompt_hash` values (`prompt_hashes`, empty when the program reports none). When `compare` finds a worse or better score whose prompt hashes differ from the baseline's, it keeps the status, so a worse score still exits 1, and ends the line with `prompt changed since the baseline`. The summary then counts those scores and says to rebuild the baseline if the prompt change was intended. A baseline without hashes, or a program that reports none, gives no mark.

A changed case gets the same treatment. Each run row carries `answer_key_sha256` (null without an answer key), and `baseline` keeps a fingerprint of each case's file hashes and key hash (`case_hashes`). When `compare` finds a worse or better score whose fingerprint differs from the baseline's, it keeps the status and ends the line with `case changed since the baseline`; the summary counts those scores and says to rebuild the baseline, or rescore the kept outputs, if the case change was intended. A baseline without `case_hashes` gives no mark. The reason is in [docs/decisions/006-answer-key-and-case-hashes.md](decisions/006-answer-key-and-case-hashes.md).

Use `--parallel N` to run at most N programs at once, repeats included. `--parallel 1` runs them strictly one after another, which a program that loads a large local model needs. N must be 1 or more. Without the option, Inspect decides how many run at once. A paid run always goes one at a time, so `--paid` with `--parallel` above 1 is refused.

Each program may run for 300 seconds; `--timeout SECONDS` changes the limit. A program still running at the limit is stopped, and its row gets the error `exit -1: timed out`.

`compare` judges each score once per condition, over all the cases the run and the baseline both hold. The change is the mean over those cases of (run mean − baseline mean). A shuffle test asks how often a change that large comes from dealing each case's values into baseline and run at random, inside that case only. The score is worse or better when that happens less than 1 time in 100 (p < 0.01) and the change is larger than `--tolerance` (default 0); otherwise it is `same`, which means no change was shown, not that there is none. Under a worse or better score the report lists every case with its baseline mean, run mean and change. The reason is in [docs/decisions/007-shuffle-test-verdict.md](decisions/007-shuffle-test-verdict.md).

With few repeats no data can reach p < 0.01, and the score reads `CAN'T TELL ... too few repeats`, which does not fail the run: one repeat against one is such a case over up to seven cases, and five against five over one case is enough. The test takes each repeat as an independent run, so repeats that are copies of one output overstate how sure it is.

`compare` exits 1 when a score is worse, a case is missing or a row has an error. The summary line counts scores, with a case that is missing counted once per score.

A baseline without per-repeat values (`values`, written since 0.5.0) is judged the older way: each case on its own, worse or better when its mean moved by more than both `--tolerance` and twice the larger standard deviation of the repeats. The report then ends by saying to rebuild the baseline.

## Comparing over time

A score is comparable with another only when both came from the same scorer version, so every comparison within one study should use one release of this package. Record the release (`scorer_versions` in the run file) with the study.

A scorer will change during a long study. To keep the old and new scores comparable, keep the outputs and score them again, instead of running the program again and getting new outputs:

```bash
ai-output-evals baseline run.json -o baseline.json --keep-outputs baseline-outputs.json
# later, with a newer release installed:
ai-output-evals rescore baseline-outputs.json --cases cases/ --out run.json --baseline baseline.json
ai-output-evals baseline run.json -o baseline.json --keep-outputs baseline-outputs.json
```

`--keep-outputs` is opt-in: a baseline of real recordings must never pick up private outputs by default. It writes a second file (schema `ai-output-evals-outputs-1`) with each row's output and provenance, and the baseline records that file's name and SHA-256 under `outputs`. `rescore` scores each output with the installed scorers and writes an ordinary run file, marking each row with the release that rescored it (`rescored_with`); it takes seconds, runs no program and reads no key. It refuses an entry whose case files no longer match the `input_sha256` in its provenance, and, with `--baseline`, an outputs file whose hash differs from the one the baseline records. At the end of a study, rescore all kept outputs with any one release, so every score in the study comes from the same scorers. The reason is in [docs/decisions/002-kept-outputs.md](decisions/002-kept-outputs.md).

## Money guard

By default every API-key-like environment variable (`*_API_KEY`, `*_TOKEN`, `*SECRET*`, `*PASSWORD*`, provider prefixes such as `ANTHROPIC_` and `OPENAI_`, and similar) is removed before the program starts. A paid run is opt-in:

```bash
ai-output-evals run cases/ --cmd "my-program {case} {out}" --paid anthropic --model claude-sonnet-5-5 --max-cost 2.00
```

It prints a rough estimate from a dated price table (`ai-output-evals prices`), asks you to type a confirmation phrase at a terminal, passes that one provider's key and nothing else, runs one case at a time, and stops starting programs once spend reported through `meta` token counts reaches the cap. A program that reports no token counts is charged the full estimate for each run. The estimate assumes 4,000 output tokens per run; set `--est-output-tokens N` to what your program writes, thinking included. The cap is checked before each run, counting runs in progress, so only a single run's own cost beyond its estimate can overshoot it. The reason for this design is in [docs/decisions/001-money-guard.md](decisions/001-money-guard.md).

## Using the `inspect` command

Installing the package registers `ai_output_evals/eval_cases` and the `output_evals` scorer with Inspect. The program runs in a scrubbed environment, so give its full path if it is not on `PATH`:

```bash
inspect eval ai_output_evals/eval_cases -T cases=examples/bergman -T cmd="/path/to/python -m ai_output_evals.replay {case} {out}" --model mockllm/model
```

The command works the same in an editable install (`uv sync`). The model is never called; `mockllm/model` only satisfies Inspect.

## Checking cases without a run

`ai-output-evals check <cases>` loads and validates every case folder with the installed version and runs nothing: no program, no model, no key, no cost. It prints one line per case, marks the held-out ones and counts them, lists any id that more than one folder holds (`duplicate <id>: <folders>`), and exits 0 when all are valid, 1 when any is invalid (naming the case and why) or an id is used twice, 2 when it cannot run (no such folder, no cases, unreadable files). Use it to see whether your cases still load after an update.
