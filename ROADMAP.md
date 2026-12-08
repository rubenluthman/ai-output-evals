# Roadmap

## Active

- `baseline` accepts a run where every row has an error: it writes a baseline with no entries and exits 0, and every later `compare` against it passes. `rescore` already refuses such a run.

## Icebox

- Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- Verifier precision, recall and F1 against human-labelled errors.
- Retention of a note's content between two versions of a program.
- Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- Validation of the scorers against human judgement, mostly English.
- Replay of paid calls for any language, for example through a recording proxy.
