# Changelog

## [Unreleased]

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
