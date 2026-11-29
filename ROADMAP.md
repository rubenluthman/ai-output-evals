# Roadmap

## Active

- Skip the tests for a docs-only change: list the docs under `docs_only` in `.commit-checks.json`, with every doc the package ships under `except`, and have `scripts/verify_commit.sh` run the tests only when `scripts/commit-checks docs-only` exits nonzero.

## Icebox

- Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- Verifier precision, recall and F1 against human-labelled errors.
- Retention of a note's content between two versions of a program.
- Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- Validation of the scorers against human judgement, mostly English.
- Replay of paid calls for any language, for example through a recording proxy.
