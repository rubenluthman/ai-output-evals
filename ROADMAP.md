# Roadmap

## Active

- A language check that flags a note written in a different language than its case. A Swedish case that gets an English note today shows up only as low `grounding`, which hides the cause.
- Word error rate scorer through the optional `jiwer` extra, so speech engines can be compared on the same recordings. No scorer handles speech output yet.

## Icebox

- Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- Verifier precision, recall and F1 against human-labelled errors.
- Retention of a note's content between two versions of a program.
- Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- Validation of the scorers against human judgement, mostly English.
- Public release: visibility, `CONTRIBUTING.md` with a CI prose check (move README's Development and House style sections into it), `CITATION.cff`, citable archive.
- Replay of paid calls for any language, for example through a recording proxy.
