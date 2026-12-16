# A model that picks one answer is scored by its own command, over all rows
Status: Active · 2026-12-16

## Decision

Metrics for a model that picks one of several labeled options with a confidence come from the command `ai-output-evals picks`, not from a scorer. It reads the model's probabilities and the labels for every row and prints a text report; it writes no file and has no version. A tie goes to the first option in the line's order, a cutoff takes the confidence at it and above, calibration bins are closed below, and a row counts as overruling the default only when the default was its sole right answer. The definitions are in [docs/picks.md](../picks.md), the code in `src/ai_output_evals/picks.py`.

## Why

A scorer reads one output of one case folder. Calibration, a review budget and a comparison with a rule need every row at once, as `compare` does, and hundreds of labeled rows are not case folders. No library that was checked covers the review budget or the order swap, and the ones that cover calibration need numpy, which the core does not use.

The tie, cutoff and overruled definitions reproduce every number of an earlier scoring script on two result sets, so numbers reported before and after the move stay comparable.

Undoing this would break something people rely on: a definition changed later would break comparisons with earlier reports.

## What we gave up

- **No versions.** Reports carry no scorer version, so a changed definition shows only in the changelog.
- **No baseline.** `compare` cannot track these numbers over releases; a person reads two reports.
- **A text report only.** A script that wants the numbers parses the lines or calls the functions.

## Revisit if

Someone needs to gate a release on these numbers, or wants them beside the scores of a run.
