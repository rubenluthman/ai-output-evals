# Roadmap

## Active

- Held-out cases: an optional `case.json` field marks a case as held out, and `run` and `compare` keep those cases apart from the rest, so a program tuned against the everyday cases is checked before a release on cases it was never tuned against. An added optional field keeps the schema names (ADR-0003).

## Icebox

- Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- Verifier precision, recall and F1 against human-labelled errors.
- Retention of a note's content between two versions of a program.
- Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- Validation of the scorers against human judgement, mostly English.
- Replay of paid calls for any language, for example through a recording proxy.
