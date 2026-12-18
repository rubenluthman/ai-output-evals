# Review records

`ai-output-evals reviews` keeps and checks the records of a layered review: several layers (a script, a model, a second model) each raise findings or judge another layer's findings, and a person decides a sample of what they said. The records are one append-only file. Counts and rates come from reading it, so anyone can recount a figure by hand. The commands need no extra and no network.

## Folder

A records folder holds `records.jsonl`. Sampled test items go in a separate folder's `seeds.jsonl`, so the layers never see them. The writer refuses a folder inside a git work tree (even one not made yet), because records of what a person decided must not travel with the code under review.

Every line is one JSON object with `schema` (`ai-output-evals-review-1`), `kind`, `id` (unique in the file) and `at` (UTC time). The writer, `reviews.append(folder, record)`, fills `schema`, `at` and `key`, checks the record against the earlier lines, takes an exclusive lock, and writes one whole line. A mistake is corrected by a new record with `supersedes` and `reason`, never by an edit.

## Kinds

| Kind | One line says |
| :--- | :--- |
| `setup` | Layers (name, rank, confidence kinds), categories (name, definition, threshold, `judgeable`), `dataset` (`development`, `pilot` or `final`), the vocabulary version and where paths start. A later setup may add and may not change or remove |
| `wave` | A set of variants (layer, model, settings, prompt hash, categories covered), the seed and the draw rates |
| `review` | One run of a variant over a subject and round: `commit` or `tree`, `scope`, `covers`, optional `arm` (a layer's run outside the pipeline) and `reconstructed` |
| `finding` | A claim at an item and place, with category and confidence. `key` is `item\|category\|location` |
| `judgment` | A layer's call on a finding: `keep`, `drop` or `merge` (with `into`) |
| `verdict` | A person's call on a question: `defect`, `fine` or `unsure`, with `basis` and `picked_at` |
| `defect`, `fix` | A defect known from outside the review, and the commit that fixed it |
| `audit` | A seeded draw from the dropped findings or from the items no layer flagged |
| `batch` | The map from a question page's ids back to findings or items, with the SHA-256 of the page |
| `retract` | Takes a record out of every figure, with a reason |

A `|` in a finding, defect or seed `item`, `category` or `location` is refused, because it joins the key.

A finding's state comes from the judgments of the layers in rank order: the first call that is not `keep` decides, and `merge` follows its `into` chain to a finding that stands for the group. A finding that no layer drops or merges survived.

## Commands

| Command | What it does |
| :--- | :--- |
| `reviews check FOLDER` | Reads every line against the rules above. Exit 0 clean, 1 problems, 2 cannot run. Also lists a wave whose `analysis_plan` file changed (a problem when `dataset` is `final`, a note otherwise). `--repo R --paths GLOB…` lists commits that touch the paths and have no review line. `--first-seen` prints the wave each finding key was first raised in |
| `reviews sample FOLDER` | Draws an audit of the dropped findings or the unflagged items: `max(ceil(rate × population), min)`, capped at the population, with a seeded draw over the population in file order. `--strata FILE` draws each stratum on its own. Writes an `audit` line |
| `reviews questions FOLDER` | Prints the question page as JSON and writes its `batch` line |
| `reviews verdicts CHOICES` | Reads the page's choices and writes the `verdict` lines |
| `reviews report FOLDER` | Prints the figures below, each with its count, interval and the records behind it. `--json FILE` writes the same as JSON. `--repo R` reads git history for the presence rule; `--seeds DIR` is required when the setup says `seeds: true`; `--subject`, `--include-reconstructed`, `--cutoffs 0.5,0.9`; `--miss-target T` picks each layer's cutoff by fixed-sequence testing, at error level `--alpha` (default 0.05) |

### The question page

The page shows each question as an opaque id (`q01`, `q02`, …) with the item and the place. It does not show the layer, call, confidence, claim, category or any id from the records, so the person decides without knowing what a layer thought. Questions come from surviving findings, the audit draws, seeded items, and a repeat of some earlier verdicts after `--repeat-after` days. A share of questions is asked in a decide-first form: the person picks before the layers' flags appear, then may revise. The `batch` line holds the id map; the page text is hashed so the file can be checked later.

`reviews verdicts` maps each pick through the batch. A pick that has not changed since the last import adds no line; a changed pick adds a verdict that supersedes the old one. A revised decide-first pick links to the first with `revises` and sets `flags_shown`.

### The report

`reviews report` reads the records and counts. Every figure is a share or a count with the `[record id, weight]` pairs it is the sum of, so a reader can recount it. The JSON schema is `ai-output-evals-review-report-1`; a reader must ignore fields it does not know. Calibration and agreement entries carry their statistics in a `statistics` object.

- **Weights.** A surviving finding weighs 1. A dropped finding that an audit drew weighs the dropped population divided by the number drawn in that audit: 12 drops and a draw of 10 give 1.2 each. A drop that was not drawn has no weight and sits in no figure. A merged finding takes the fate, verdict and weight of the finding it merges into, and a cluster of merged findings is one defect unit.
- **Yardstick.** Only a blind verdict on an objective question counts: `flags_shown` false, not a repeat, not a revision. Taste verdicts get their own section. Verdicts shown with the flags feed the flags section only. `unsure` counts in neither term of a precision. A category the owner cannot judge shows counts and no precision.
- **Intervals.** Where every row weighs 1, the Wilson interval (3 of 4 gives 0.30 to 0.95; 0 of 10 gives 0 to 0.28). Otherwise a stratified bootstrap that resamples whole clusters (10,000 draws, seed 0); a stratum with no event takes its own Wilson bound. The method is printed beside each interval.
- **Recall.** Known-defect recall counts a pass only if it looked at the item, covered the category and reviewed a state that had the defect: by git ancestry for a commit, by equal tree or `seen_by` for an uncommitted state. A defect settled for later (`roadmap`, `hold`) is charged to the passes before the settling verdict. A defect raised, dropped and not drawn is listed as an escape and left out of the weighted figures. Recall is an upper bound: a defect nobody raised and nobody found counts nowhere. The estimated recall adds the defects found by the unflagged audit, each at its weight.
- **Calibration.** Per layer and confidence kind, never mixed: findings' confidence against whether the owner called them defects, and a judgment's confidence against whether the call was right (a `drop` the owner called fine is right).
- **Statistics of confidence.** For each layer and confidence kind, over the weighted rows of the calibration above. A bootstrap interval resamples whole clusters within each stratum (10,000 draws, seed 0, 2.5th and 97.5th percentiles).

  | Statistic | Method and source |
  | :--- | :--- |
  | Brier score | Weighted mean of (confidence − outcome)², with a bootstrap interval (Brier, Monthly Weather Review, 1950) |
  | Reliability curve | The isotonic fit of outcome on confidence by pool-adjacent-violators, so no bin choice (CORP: Dimitriadis, Gneiting and Jordan, PNAS, 2021) |
  | Split of the Brier score | Miscalibration (Brier score minus the fit's score) − discrimination (the overall share's score minus the fit's score) + uncertainty (share × (1 − share)); the three add up to the Brier score (same paper) |
  | Calibration error | The weighted gap between confidence and share right on about n^(1/3) bins of equal row count (Roelofs, Cormier, Ganti and Mozer, "Mitigating bias in calibration error estimation", AISTATS, 2022), beside the 2.5th to 97.5th percentile range it takes over 1,000 seeded draws of outcomes from the confidences themselves. The ten fixed bins stay as the counts above, and `picks` is unchanged |
  | Consistency band | The 2.5th to 97.5th percentile of the reliability curve over the same 1,000 draws, at each confidence: the bends that chance alone makes (Dimitriadis, Gneiting and Jordan, PNAS, 2021) |
  | AUROC | Weighted share of (right, wrong) pairs ranked correctly, ties counting half, with a bootstrap interval (Hanley and McNeil, Radiology, 1982) |
  | Average precision | Step sum of precision over recall at each distinct confidence, high to low, with a bootstrap interval (the definition used by scikit-learn) |
  | Risk and coverage | At each cutoff, the weight accepted over the total, and the weighted share wrong among the accepted, each risk with a bootstrap interval (Geifman and El-Yaniv, NeurIPS, 2017) |

- **Marginal catches.** Per layer: the known defect units only that layer raised, and its added false flags, the findings the owner's blind verdicts called fine that no other layer raised in the same cluster.
- **Miss rate by confidence fifth.** For each layer's drops: in each equal-count fifth of the confidence range, the weighted share the owner called a defect, with a Wilson interval (a bootstrap interval when the rows are weighted), and whether the share falls steadily. Trust a cutoff only where it does. Only dropped findings carry a confidence, so unraised findings are not in it.
- **Chosen cutoff.** With `--miss-target T`, the cutoffs are tested from the strictest down, each by the exact one-sided Clopper-Pearson bound on its miss rate, and the report names the last cutoff before the first whose bound exceeds T (Angelopoulos, Bates, Fisch, Lei and Schuster, "Learn then test", Annals of Applied Statistics, 2025). A cutoff that accepts nothing has no bound and is skipped. Without `--miss-target` no cutoff is chosen.
- **Owner's agreement on repeats.** The count of repeat questions beside the share on which the owner repeated the earlier call (defect or fine), with kappa and AC1, overall and by the earlier call's basis. Fewer than 30 repeats carry a note, because 30 or more are needed (Pombo et al., 2023).
- **Statistics of agreement.** For each pair of layers over the cells both covered: Cohen's kappa (1960), Gwet's AC1 (Gwet, British Journal of Mathematical and Statistical Psychology, 2008) and Krippendorff's alpha (nominal, two raters; Krippendorff, Content Analysis, 2004) on raised or not, beside the share raised. Over the known defect units, and separately over the planted defect seeds, both layers had a pass that looked at: the 2 × 2 table of catches and misses, the double fault (both missed) and the joint misses seen over the joint misses independent layers would give (each layer's miss weight times the other's, over the total weight). A figure above 1 means the two layers miss the same things. Each statistic, the share both raised and the two raised shares come with a bootstrap interval over items (10,000 draws, seed 0).
- **Work saved.** For each cutoff (none is chosen): the weighted count at or above it, how many the owner called fine, the miss rate with an exact one-sided 95 % upper bound, the owner's minutes and the findings below the cutoff that the owner called defects.
- **Arms and seeds.** An arm's findings set no final state; they are scored by key against the blind verdicts. Seed figures are per layer, category and size class, never pooled, and never in another figure. The person's accuracy on seeds is split three ways: the layers were right (one raised a defect seed, or none raised the key of a false flag, or none flagged the item of a clean control), wrong (the opposite), or silent (no pass looked at it).

Example, from a made-up folder where a layer raised 14 findings and an audit drew 10 of its 12 dropped ones:

```text
layer reviewer (rank 2)
  precision of raised findings : 4.6 of 14 = 32.9 %, 95 % interval 8.6 - 58.6 % (stratified cluster bootstrap, 10000 draws, seed 0; ...)
    counted: [s1:1, d2:1.2, d3:1.2, d10:1.2]  of: [s1:1, s2:1, d1:1.2, d2:1.2, d3:1.2, ...]
```

## Example

An excerpt of a made-up folder (the wave and review lines are left out):

```jsonl
{"kind": "setup", "id": "s1", "layers": [{"name": "checks", "rank": 1, "confidence_kinds": ["none"]}, {"name": "reviewer", "rank": 2, "confidence_kinds": ["stated"]}], "categories": [{"name": "cat-1", "definition": "first kind", "threshold": "visible at a glance", "judgeable": true}], "paths_relative_to": ".", "item_form": "file path", "vocabulary_version": "v1", "location_form": "line", "seeds": false, "dataset": "pilot"}
{"kind": "finding", "id": "f1", "review": "r1", "item": "item-a", "category": "cat-1", "location": "x", "confidence": null, "confidence_kind": "none", "claim": "claim about item-a"}
{"kind": "judgment", "id": "j1", "review": "r2", "finding": "f1", "call": "drop", "reason": "not a defect", "confidence": 0.8, "confidence_kind": "stated"}
```

The writer adds `schema`, `at` and `key` (`item-a|cat-1|x`) to each line. With these lines `f1` is dropped by the `reviewer` layer, so it is in the population an audit draws from and a question about `item-a` can ask whether the drop was right.

Readers must ignore fields they do not know. An added optional field keeps the schema name; any other change gets a new name (D-003).
