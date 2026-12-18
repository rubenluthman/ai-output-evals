# Architecture

`ai-output-evals` has a dependency-free core and a thin Inspect layer.

## Parts

| Module | Role |
|---|---|
| `text.py` | Tokens, sentences, stopwords, word matching for English and Swedish |
| `scorers.py` | The versioned scorers and their registry. Pure functions of a `Case` and an `Output` |
| `runner.py` | Case folders, argument substitution, reading `output.json` (`note`, `answers`, `transcript`), provenance |
| `replay.py` | A program that replays recorded outputs; the `replay` provider and the self-test fake |
| `guard.py`, `providers.py` | Key removal, paid-run plan and confirmation, spend ledger, dated price table |
| `inspect_ext.py` | The `eval_cases` task and `output_evals` scorer, registered through the `inspect_ai` entry point |
| `export.py` | Inspect logs to the tidy run file |
| `compare.py` | Baseline summary and run-to-run comparison, pure Python |
| `outputs.py` | Kept outputs file and `rescore`, pure Python: scores saved outputs again, runs no program |
| `picks.py` | Metrics for a model that picks one labeled answer with a confidence, pure Python (D-008) |
| `reviews.py` | Review records: writer, checker, audit draws, blind question page, the report with its intervals and statistics, the seed guard, standard library only (D-009); scikit-learn and `krippendorff` are test-only cross-checks |
| `pytest_reviews.py` | A pytest plugin, loaded only with `-p ai_output_evals.pytest_reviews`: writes the results of matched tests as one `review` and its `finding` lines through `reviews.append`; imports only the standard library, pytest and the package |
| `cli.py` | `ai-output-evals run`, `score`, `baseline`, `rescore`, `compare`, `check`, `prices`, `picks`, `reviews` (`check`, `sample`, `questions`, `verdicts`, `report`, `seed-guard`) |

## Data flow

1. `ai-output-evals run` builds the task. For a paid run the task constructor shows the estimate and requires the typed confirmation, then builds the program environment with keys removed.
2. Inspect runs one sample per case and repeat. The solver starts the program with exactly the guard's environment (`run_program`, not Inspect's `subprocess` helper, which adds the parent environment back), reads `output.json` and records provenance.
3. The scorer calls the pure scorers and stores values, versions and details in the sample's score.
4. `export.py` writes `run.json`, one row per case, condition and repeat. `ai-output-evals baseline` summarises it; `ai-output-evals compare` checks a run against the summary. With `--keep-outputs`, `baseline` also writes the rows' outputs to their own file, and `ai-output-evals rescore` turns that file back into a run file with the installed scorers (D-002).

Inspect is used with the `mockllm` model because the solver never calls a model; the program under test does whatever it does outside Inspect.

## Contracts

| Boundary | Reader | Format |
|---|---|---|
| Case folder | Case authors | `case.json` plus files, see [docs/cases.md](docs/cases.md) |
| `answer_key.json` | Case authors | Optional, beside `case.json`: question id to a list of accepted answers. Outside `input_sha256`; its SHA-256 is `Case.answer_key_sha256`. Programs must not read it. See D-006 |
| `output.json` | Program authors | `note`, `answers`, `transcript`, `meta`, see [docs/running.md](docs/running.md#program-contract) |
| `run.json` | Analysts | schema `ai-output-evals-run-1`; rows carry `output` (optional, absent in files from before 0.4.2) and `answer_key_sha256` (optional, null without a key); optional `held_out` (the set the run holds, absent means everyday) and `left_out` (case ids in the other set, absent means none) |
| `baseline.json` | Reviewers, committed | schema `ai-output-evals-baseline-1`; entries carry `values` (each repeat's score, absent before 0.5.0), `prompt_hashes` and optional `case_hashes` (sorted fingerprints of a case's `input_sha256` and answer key hash, D-006); optional `outputs` holds the name and SHA-256 of the kept outputs file; optional `held_out`, copied from the run (absent means everyday) |
| `records.jsonl` | Reviewers | schema `ai-output-evals-review-1`, append-only; an added optional field keeps the name, readers ignore unknown fields (D-009, [docs/reviews.md](docs/reviews.md)) |
| Question page | The person deciding | schema `ai-output-evals-review-questions-1`: opaque ids with item and place; the `batch` line maps the ids back |
| Review report | Analysts | schema `ai-output-evals-review-report-1` from `reviews report --json`: every number is `{total, ids: [[record id, weight], ...]}` and `total` is the sum of the weights; calibration and agreement entries hold their statistics in a `statistics` object; `cutoff_choice` is empty without `--miss-target`; readers ignore unknown fields |
| Outputs file | Whoever rescores | schema `ai-output-evals-outputs-1`: per row condition, case, repeat, output, provenance; optional `held_out`, copied from the run (absent means everyday). Opt-in, see D-002 |

## Release gate

`scripts/consumers-gate --to <tag> --pins <file> --baseline <path>` is the gate for the shared commit-checks `roll-out`. For each consumer in the pins report (`commit-checks pins --json`) that loads this package, it compares the `scorer_versions` in the consumer's baseline (`<consumer path>/<path>`) with the scorers defined at `<tag>`, read with `git show`. It prints `{"<consumer>": {"decision": "go" | "hold", "reason": "..."}}`. A consumer is held when a scorer version changed, a scorer the baseline records was removed, or the baseline can't be read. A scorer that is new in the release holds no one: `compare` checks only the scorers the baseline names and lists new scores as new. The reason says "rescore the kept outputs" when the baseline names an outputs file (see "Comparing over time" in [docs/running.md](docs/running.md#comparing-over-time)), and "rebuild the baseline" otherwise. It exits 1 and holds everyone when the tag or the pins file can't be read.
