# `compare` judges each score once over all cases with a shuffle test
Status: Active · 2026-12-16

## Decision

`compare` gives one verdict per condition and score, over every case the run and the baseline both hold. The change is the mean over those cases of (run mean − baseline mean). The test shuffles values between baseline and run inside each case only, never across cases: all labelings when there are at most 10,000 of them, 10,000 random shuffles otherwise. A score is worse or better when the two-sided p is below 0.01 and the change is larger than `--tolerance`. When the numbers of repeats make p < 0.01 impossible, the score reads "can't tell: too few repeats", which does not fail the run. The baseline keeps each repeat's value as `values`; a score whose baseline lacks them keeps the earlier rule, each case against twice the larger standard deviation. A program can read its repeat number as `{repeat}`, so that its repeats can differ. The code is in `src/ai_output_evals/compare.py`.

## Why

The earlier rule judged each case against the spread of its single runs. A program run at temperature 0 with a fixed seed writes copies, so every spread was 0 and any change read as worse or better: changing only the date line of a prompt read three to five scores as worse in each of six trials. With repeats that vary and one shuffle test per score, the same change read as no change in all five pairings tried, and a prompt known to be better still read as better in all four sets tried.

Varying the repeats alone does not help the earlier rule, because its band is the spread of single runs, not of the average, so more repeats make it blinder. On one real but small prompt change, the band caught a fall in `grounding` in 39 %, 24 % and 15 % of comparisons at 3, 5 and 8 repeats; the shuffle test caught it in 10 %, 29 % and 55 %.

Undoing this would break something people rely on: consumers act on `compare`'s verdict, and the earlier rule would again call repeat noise a change, or, with more repeats, miss real ones.

## What we gave up

- **Small changes are missed.** At 5 repeats against 5 over four cases, a `grounding` change must be about 0.16 on average to be caught 80 % of the time. "Same" means "not shown", not "no change".
- **One repeat says little.** A changed score compared once against once over fewer than 8 cases reads "can't tell".
- **Copies count as evidence.** The test takes each repeat as an independent run. Repeats that are copies of one output make a change look more certain than it is, so a program that should be judged this way varies its repeats, for example with a seed from `{repeat}`.
- **One line per score.** The verdict is for all the cases together: a large fall in one case can be hidden by rises in others. The report lists each case under a verdict, but a score that reads "same" lists none.
- **The floor counts sizes, not values.** When only a few cases differ between the two runs, the score can read "same" where no such data could reach p < 0.01.

## Revisit if

A consumer misses a change that mattered because it read "same", or scorers give values so coarse that the shuffle test cannot reach p < 0.01 at the repeats people can afford.
