# Programs run without API keys unless a paid run is confirmed
Status: Active · 2026-11-18

## Decision

`ai-output-evals` removes every API-key-like environment variable from a program's environment before it starts. The match covers names containing `API_KEY`, `SECRET`, `TOKEN`, `PASSWORD`, `CREDENTIAL`, `PRIVATE_KEY`, `ACCESS_KEY` or `AUTH`, and names starting with a provider prefix such as `ANTHROPIC`, `OPENAI`, `GEMINI`, `GOOGLE`, `AWS_` or `GITHUB`. This is the default for every run, in every provider slot.

A paid run is the only way a key reaches a program, and it needs all of these:

- `--paid <provider>`, `--model` with a price in the dated table in `src/ai_output_evals/providers.py`, and `--max-cost` greater than zero. A missing piece refuses the run.
- A rough cost estimate shown first, then a confirmation phrase typed at a terminal. No flag or argument skips it, and a run without a terminal is refused. The confirmation lives in the task constructor, so `inspect eval` cannot bypass it.
- Only that provider's key is passed on, nothing else from the environment that looks like a key.
- Before each program starts, the ledger checks that spend so far, plus the estimates of runs still in progress, plus the estimate for this run stays under the cap, and reserves that estimate. The reservation holds even if cases run in parallel, as they can when Inspect is started directly. `ai-output-evals run` also runs one case at a time. After each run it adds the cost from the `input_tokens` and `output_tokens` the program reports, or the full estimate when it reports none, reports counts that are not whole numbers of zero or more, or fails partway. Once spend reaches the cap, the remaining cases are recorded as skipped.

Providers have a kind: `replay` (recorded outputs), `local` (a model on this machine) and `paid`. New providers register in code with their key variables and prices. A paid model without a price is refused, never guessed.

## Why

Evaluation programs call hosted models many times, and a run repeats every case. A mistyped command, a script that loops, or a program that quietly falls back to an environment key can spend real money before anyone looks. The owner must never pay by accident, so the safe state is the default: no key, no cost. Spending needs a deliberate act that names a provider, a model and a ceiling.

An AI that removed this guard "to make runs work" would cost money without anyone deciding to spend it, which is why the decision is recorded.

## What we gave up

- **Convenience.** Programs that read a key from the environment fail on a normal run. A paid run needs a person at a terminal, so it cannot run unattended in CI.
- **A hard ceiling.** The cap is checked between runs. One run can overshoot it, and a program that under-reports tokens makes the ledger lag. The estimate is charged when counts are missing or invalid, which errs on the safe side.
- **Parallel paid runs.** A run that would not fit beside those in progress is skipped, so parallel paid runs finish fewer cases than the cap allows.
- **Live prices.** The table is dated and entered by hand. A stale price makes the estimate wrong, so the date is printed with every estimate and an unknown model is refused.

## Revisit if

A provider offers per-key spend limits that the program can rely on, or runs need to go unattended with a budget set outside the machine.
