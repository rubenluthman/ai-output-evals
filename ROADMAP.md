# Roadmap

## Active

- A language check that flags a note written in a different language than its case. A Swedish case that gets an English note today shows up only as low `grounding`, which hides the cause.
- Word error rate scorer through the optional `jiwer` extra, so speech engines can be compared on the same recordings. No scorer handles speech output yet.
- Keep each case's program `prompt_hash` in the baseline, and have `compare` mark a moved score whose prompt hash differs from the baseline's as "prompt changed since the baseline" instead of only worse or better. A consumer changed its prompts without rebuilding its baseline, and every later run showed the intended changes as regressions. The mark also separates an intended change from a note that changed under the same prompt, which points at the build or the model.

## Icebox

- Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- Verifier precision, recall and F1 against human-labelled errors.
- Retention of a note's content between two versions of a program.
- Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- Validation of the scorers against human judgement, mostly English.
- Replay of paid calls for any language, for example through a recording proxy.
