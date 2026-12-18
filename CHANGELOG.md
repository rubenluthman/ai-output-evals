# Changelog

## [0.7.0] - Unreleased

- New command `reviews` keeps and checks the records of a layered review, draws audit samples and builds a blind question page. See [docs/reviews.md](docs/reviews.md).
- `reviews report` prints the figures of a layered review, each with its count, a 95 % interval and the records behind it, as text or JSON.
- `reviews report` adds calibration (Brier score with its split, reliability curve with a consistency band, error on equal-count bins), discrimination (AUROC, average precision, risk and coverage), agreement (AC1, alpha, joint misses, intervals), marginal catches, the miss rate by confidence fifth, a cutoff chosen by fixed-sequence testing (`--miss-target`), the person's agreement on repeat questions and the person's accuracy on seeds split by whether the layers were right, wrong or silent.
- New pytest plugin `ai_output_evals.pytest_reviews` writes a test suite's failures as review records, and `reviews seed-guard` refuses a commit or release that holds planted content. See [docs/reviews.md](docs/reviews.md).
- Review records may live inside one git repository: an optional `records_repo` on `setup` and `seed` names its root commit, and the writer and the plugin refuse every other repository. See [docs/reviews.md](docs/reviews.md).

## [0.6.0] - 2026-12-16

- New command `picks` scores a model that picks one labeled answer with a confidence: share right by cutoff, calibration, a review budget against a rule and the pick under swapped options. See [docs/picks.md](docs/picks.md).
- Decision records moved from `docs/adr/` to `docs/decisions/` and renamed D-NNN. No behavior change.

## [0.5.0] - 2026-12-16

- `compare` judges each score once over all cases with a shuffle test (p < 0.01) instead of case by case against the noise band, and reads "can't tell: too few repeats" where the repeats cannot show a change (ADR-0007). Baseline entries keep each repeat's value as `values`; an older baseline is judged as before and the report says to rebuild it. One repeat against one reads "can't tell" when there are fewer than 8 cases.
- A command can read its repeat number as `{repeat}`.
- A heading line in bold or ending in a colon (`**Summary:**`) now counts as the listed `fixed_lines` entry. `grounding` and `unsupported` are version 5 and `language` version 2. A consumer is held at its next roll-out until it rescores its kept outputs.

## [0.4.7] - 2026-12-09

- `fixed_lines` now reads a curly apostrophe (’) as a straight one ('), so a listed heading drops from the note however the program spells its apostrophe. `grounding` and `unsupported` are version 4. A consumer is held at its next roll-out until it rescores its kept outputs; one rescore covers 0.4.6 and 0.4.7.

## [0.4.6] - 2026-12-09

- Swedish matching inside a longer word now applies to words, never numbers. `terms` is version 2: the term *1000* is no longer found in *10000* and is reported as misspelled. `questions` is version 3: a key with a hyphen or apostrophe, such as *Saint-Exupéry*, now matches its genitive. A consumer is held at its next roll-out until it rescores its kept outputs.
- A curly apostrophe (’) now reads as a straight one (') in every scorer, so the same word written both ways matches. `grounding` and `unsupported` are version 3 and `wer` version 2. A consumer is held at its next roll-out until it rescores its kept outputs.

## [0.4.5] - 2026-12-09

- `questions` is version 2: a case may hold an `answer_key.json` of accepted answers, and an answerable question counts only when its answer contains one (`wrong_answer` otherwise). A question without a key scores as before and is listed as `unchecked`. The key is outside the case hash, so `rescore` applies a corrected key to kept outputs. A consumer is held at its next roll-out until it rescores.
- `compare` marks a worse or better score `case changed since the baseline` when the case files or the answer key differ from the baseline's, as it does for a changed prompt; the exit code is unchanged. Run rows gain `answer_key_sha256` and baseline entries `case_hashes`.

## [0.4.4] - 2026-12-08

- Security: the program under test got every API key in the environment, because Inspect's subprocess helper added them back after the money guard removed them. It now gets only the guard's environment. Rotate any key that was set while an untrusted program ran under 0.4.3 or earlier.
- `run` reports a program that cannot start as an error on its rows and exits 1, instead of reporting success. When a run stops part way, the cases that never ran still get a row, marked as not run. `baseline` refuses a run where every row has an error, which used to write an empty baseline that every later run passed.
- `check` reports a case id that more than one folder holds, or that is not a non-empty string, and exits 1; `run` and `rescore` refuse such a set and exit 2. A copied folder marked held out with its old id used to put one case in both sets.

## [0.4.3] - 2026-12-08

- Held-out cases: a `case.json` with `"held_out": true` is left out of `run` and the `inspect` task unless you ask with `--held-out` (`-T held_out=true`), which runs only those cases. `check` marks them.
- Run, baseline and outputs files record their set. `compare` refuses to mix the sets and reports a case that moved to the other set as `MOVED`, not `MISSING`; `rescore` leaves such a case's kept outputs out with a warning.

## [0.4.2] - 2026-11-28

- Run rows carry the program's `output`. `baseline --keep-outputs FILE` writes the outputs to their own file and records its hash; the new `rescore` command scores them again with the installed scorers in seconds, with no program and no key, so scores before and after a scorer change stay comparable.
- A scorer that is new in a release no longer holds a consumer in `scripts/consumers-gate`; a changed or removed scorer still does.

## [0.4.1] - 2026-11-27

- `pip install 'ai-output-evals[inspect]'` also installs `jiwer`, so the bundled examples load and run with the runner extra alone. `run` and `score` report a case that will not load in one line and exit 2, instead of a traceback.

## [0.4.0] - 2026-11-27

- `baseline` keeps each case's program `prompt_hash`, and `compare` marks worse or better scores whose prompt changed since the baseline. The exit code is unchanged.
- New `language` scorer flags note sentences written in a different language than the case, so a Swedish case with an English note no longer shows up only as low `grounding`. The Swedish stopword list gains `i`; no other score changes.
- New `wer` scorer, the word error rate of a speech engine's `transcript` against a case's `reference_transcript`, through the optional `jiwer` extra (`pip install 'ai-output-evals[speech]'`). Cases can list `recordings` to show that engines heard the same audio.

## [0.3.2] - 2026-11-27

- New `ai-output-evals check <cases>` loads and validates case folders and runs nothing, so it costs no money and needs no model.
- New `scripts/consumers-gate` tells the shared roll-out to hold a consumer when a release changes a scorer version its baseline records.

## [0.3.1] - 2026-11-27

- A paid run whose program reports negative or non-integer token counts is charged its cost estimate, so bad counts can no longer lower spend under the cap.
- A case whose `terms` holds an empty or punctuation-only entry is refused when it loads, instead of scoring that term as correct. Scores of valid cases are unchanged.
- `ai-output-evals compare --tolerance` must be a finite number of zero or more.

## [0.3.0] - 2026-11-22

- Breaking: `facit` is now `ai-output-evals`. The distribution is `ai-output-evals`, the import is `ai_output_evals`, the command is `ai-output-evals`, and `python -m ai_output_evals.replay` replaces `python -m facit.replay`.
- Breaking: the Inspect task `facit_cases` is now `eval_cases` and the scorer `facit` is now `output_evals`: `inspect eval ai_output_evals/eval_cases`. The environment variables are now `AI_OUTPUT_EVALS_*`.
- Breaking: the schema ids are now `ai-output-evals-run-1` and `ai-output-evals-baseline-1`, and the row field `facit_version` is `ai_output_evals_version`. Existing baselines must be rewritten with the new id.

## [0.2.0] - 2026-11-19

- `fixed_lines` in a case lists lines a program writes in every note, such as its section headings; `grounding` and `unsupported` leave them out. Both scorers are now version 2, so baselines from earlier releases must be rebuilt.
- `facit run --parallel N` runs at most N programs at once, repeats included. Paid runs stay at one at a time.

## [0.1.3] - 2026-11-19

- Commit checks (secrets, paths, emails, links, house style, decision records, version guard) come from the shared commit-checks package instead of a script in this repository.

## [0.1.2] - 2026-11-18

- A paid run that fails partway is charged its cost estimate, since the program may already have spent money.

## [0.1.1] - 2026-11-18

- The money cap now holds when Inspect runs `facit_cases` directly: each run reserves its estimate before it starts. `--paid` with a free provider is refused.
- `facit compare` lists runs that failed instead of hiding them, and fails when any exist.
- A `null` field reads as missing, and an unsupported `language` names its case file.

## [0.1.0] - 2026-11-18

- Added seven deterministic scorers for English and Swedish: domain terms, source grounding, unsupported numbers, names and acronyms, `?` answers, citation validity, and structure counts.
- Added an Inspect AI extension that runs any program per case folder, records provenance and exports one row per case, condition and repeat, plus `facit compare` against a committed baseline.
- Added a money guard that removes API keys by default and gates paid runs behind a cap and typed confirmation.
- Added a set of six example cases about films by Ingmar Bergman, in English and Swedish, with planted errors and hand-worked expected scores.
