# Roadmap

## Active

- `run` reports a command that cannot start as success: its rows have no scores and no error, the summary says "0 with errors" and it exits 0. `export.rows_from_log` reads the error only from the score metadata, not from the sample's own error.
- Refuse two case folders with the same `id` in `check`, `run` and `rescore`. Today nothing detects it, and `rescore` keeps whichever folder sorts last, so a copied folder marked `held_out` without a new id puts one id in both sets.

## Icebox

- Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- Verifier precision, recall and F1 against human-labelled errors.
- Retention of a note's content between two versions of a program.
- Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- Validation of the scorers against human judgement, mostly English.
- Replay of paid calls for any language, for example through a recording proxy.
