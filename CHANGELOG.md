# Changelog

## [Unreleased]

## [0.1.0] - 2026-11-18

- Added seven deterministic scorers for English and Swedish: domain terms, source grounding, unsupported numbers, names and acronyms, `?` answers, citation validity, and structure counts.
- Added an Inspect AI extension that runs any program per case folder, records provenance and exports one row per case, condition and repeat, plus `facit compare` against a committed baseline.
- Added a money guard that removes API keys by default and gates paid runs behind a cap and typed confirmation.
- Added a set of six example cases about films by Ingmar Bergman, in English and Swedish, with planted errors and hand-worked expected scores.
