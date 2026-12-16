# Models that pick one answer

`ai-output-evals picks` scores a model that picks one of several labeled options and says how sure it is. It reads every row at once, runs no program and needs no extra.

## Inputs

**Picks file**: JSON Lines, one row per line. Each line has an `id` and one or more variants, each an object from option to probability. A variant is one way of asking, such as text or audio input, or the options given in another order. Other keys whose value is not an object are ignored. The command reads this file and writes none.

```json
{"id": "r1", "ab": {"keep": 0.8, "swap": 0.1, "skip": 0.1}, "ba": {"skip": 0.1, "swap": 0.1, "keep": 0.8}}
```

Every line must carry every variant, and each variant the same options on every line.

**Labels file**: one `id label` per line. A label names the right option, or stands for one or more options given with `--accept`.

## Options

| Option | Meaning |
| :--- | :--- |
| `--labels FILE` | The labels file. Required |
| `--accept LABEL=OPT[,OPT]` | The options that are right for a label, such as `E=keep,swap`. Without it, the label must be an option's name |
| `--default OPTION` | The answer the model has to beat by being picked always, and the one it can overrule |
| `--rule NAME=FILE` | Rows a rule would show for review, one id per line. Repeatable |
| `--average NAME=V1,V2` | A new variant, the mean of two variants' probabilities for each option. Repeatable |
| `--order-pair V1,V2` | Count the rows with the same pick in both variants. Repeatable |
| `--cutoffs LIST` | Confidence cutoffs, default `0,0.5,0.7,0.9` |
| `--budget N` | Rows a review can read. Default: the number of rows of the first `--rule` |
| `--tally LABEL[+LABEL]` | Labels to count among the reviewed rows, such as `K K+E`. Default: each label |

## The report

The **pick** of a row is its most probable option, the first in the line's order on a tie. The **confidence** is that probability.

| Line | Meaning |
| :--- | :--- |
| `rows 8: K 2, …` | Rows scored, and how many carry each label |
| `always 'keep': right 4` | Rows where the `--default` option is right: what picking it every time would score |
| `picks: …` | How often each option was picked |
| `cutoff 0.7: settled` | Rows with a confidence of 0.7 or more |
| `right`, `wrong` | Settled rows whose pick is right or not; the share is of the settled rows |
| `default overruled` | Settled rows where the default was the only right answer and the pick is another option. Only with `--default` |
| `left` | Rows under the cutoff, left for someone else to settle |
| `calibration` | Rows by confidence, in ten bins from `[0.0, 0.1)` to `[0.9, 1.0]`; only bins with rows. Each shows the mean confidence and the share right |
| `expected calibration error` | The gap between mean confidence and share right in each bin, averaged with the bin's rows as weight. 0 means the confidence matches how often the pick is right |
| `same pick with options swapped` | Rows where both variants of an `--order-pair` pick the same option |
| `review budget N` | Which rows a review of N rows would read, and what it would find. Each variant ranks all rows by the default's probability, lowest first, and by each other option's, highest first; ties keep the file's order. Each rule's rows stand above for comparison |

The bins are closed below, so the rows of the bins from 0.7 up are the rows settled at cutoff 0.7.

## Errors

The command exits 2, naming the row or option, on a row without a label, a variant missing from a line, a probability that is not a number from 0 to 1, a label that is neither an option nor listed in `--accept`, a repeated id and an unknown option or variant. A labeled row with no line in the picks file only prints a warning with the count, and the rows present are scored.

## Example

The files are in `tests/fixtures/picks/`, eight made-up rows with the options `keep`, `swap` and `skip`. A label says which is right: K keep, S swap, N skip and E either keep or swap.

```bash
uv run ai-output-evals picks tests/fixtures/picks/picks.jsonl --labels tests/fixtures/picks/labels.txt \
  --accept K=keep S=swap N=skip E=keep,swap --default keep --rule R1=tests/fixtures/picks/rule.txt \
  --order-pair ab,ba --tally K K+E N --cutoffs 0,0.7
```

```text
rows 8: K 2, E 2, S 2, N 2
always 'keep': right 4

ab
  picks: keep 2, swap 4, skip 2
  cutoff 0.0: settled 8, right 5 (62%), wrong 3, default overruled 1, left 0
  cutoff 0.7: settled 5, right 2 (40%), wrong 3, default overruled 1, left 3
  calibration:
    [0.4, 0.5): rows 1, mean confidence 0.400, right 100%
    [0.5, 0.6): rows 1, mean confidence 0.550, right 100%
    [0.6, 0.7): rows 1, mean confidence 0.650, right 100%
    [0.7, 0.8): rows 2, mean confidence 0.700, right 0%
    [0.8, 0.9): rows 1, mean confidence 0.800, right 100%
    [0.9, 1.0]: rows 2, mean confidence 0.950, right 50%
    expected calibration error 0.4875

ba
  picks: keep 3, skip 3, swap 2
  cutoff 0.0: settled 8, right 6 (75%), wrong 2, default overruled 0, left 0
  cutoff 0.7: settled 4, right 4 (100%), wrong 0, default overruled 0, left 4
  calibration:
    [0.5, 0.6): rows 3, mean confidence 0.533, right 33%
    [0.6, 0.7): rows 1, mean confidence 0.600, right 100%
    [0.7, 0.8): rows 1, mean confidence 0.700, right 100%
    [0.8, 0.9): rows 2, mean confidence 0.800, right 100%
    [0.9, 1.0]: rows 1, mean confidence 1.000, right 100%
    expected calibration error 0.2125

same pick with options swapped (ab, ba): 5/8

review budget 3
  R1                  3 rows: K 1, K+E 2, N 1
  ab lowest P(keep)   3 rows: K 1, K+E 2, N 1
  ab highest P(swap)  3 rows: K 1, K+E 2, N 0
  ab highest P(skip)  3 rows: K 0, K+E 1, N 1
  ba lowest P(keep)   3 rows: K 0, K+E 1, N 2
  ba highest P(swap)  3 rows: K 0, K+E 2, N 0
  ba highest P(skip)  3 rows: K 0, K+E 1, N 2
```
