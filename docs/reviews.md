# Review records

`ai-output-evals reviews` keeps and checks the records of a layered review: several layers (a script, a model, a second model) each raise findings or judge another layer's findings, and a person decides a sample of what they said. The records are one append-only file. Counts and rates come from reading it, so anyone can recount a figure by hand. The commands need no extra and no network.

## Folder

A records folder holds `records.jsonl`. Sampled test items go in a separate folder's `seeds.jsonl`, so the layers never see them. The writer refuses a folder inside a git work tree (even one not made yet), because records of what a person decided must not travel with the code under review. One exception: the records may live in one repository that they name. Put `records_repo` on the `setup` line (and on the `seed` line, since a seeds folder has no setup line): the 40-character lowercase hex id of that repository's root commit (`git rev-list --max-parents=0 HEAD`). Later records in the file need no name of their own. The writer refuses the folder when no record in its file names the work tree's root commit, when the work tree has no commits, when the name belongs to another repository, and when two records name different ones, so a folder in the wrong place, the reviewed repository above all, cannot pass. Folders inside a `.git` folder are always refused.

Every line is one JSON object with `schema` (`ai-output-evals-review-1`), `kind`, `id` (unique in the file) and `at` (UTC time). The writer, `reviews.append(folder, record)`, fills `schema`, `at` and `key`, checks the record against the earlier lines, takes an exclusive lock, and writes one whole line. A mistake is corrected by a new record with `supersedes` and `reason`, never by an edit.

## Kinds

| Kind | One line says |
| :--- | :--- |
| `setup` | Layers (name, rank, confidence kinds), categories (name, definition, threshold, `judgeable`), `dataset` (`development`, `pilot` or `final`), the vocabulary version and where paths start; optional `records_repo`, the root commit of the one repository the records may live in. A later setup may add and may not change or remove |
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
| `reviews seed-guard --seeds DIR` | Refuses (exit 1) a staged index, or with `--rev` a commit or tag's tree, that holds planted content. Exit 0 clean, 2 cannot run. See [The seed guard](#the-seed-guard) |
| `reviews report FOLDER` | Prints the figures below, each with its count, interval and the records behind it. `--json FILE` writes the same as JSON. `--repo R` reads git history for the presence rule; `--seeds DIR` is required when the setup says `seeds: true`; `--subject`, `--include-reconstructed`, `--cutoffs 0.5,0.9`; `--miss-target T` picks each layer's cutoff by fixed-sequence testing, at error level `--alpha` (default 0.05) |

### The question page

The page shows each question as an opaque id (`q01`, `q02`, …) with the item and the place. It does not show the layer, call, confidence, claim, category or any id from the records, so the person decides without knowing what a layer thought. Questions come from surviving findings, the audit draws, seeded items, and a repeat of some earlier verdicts after `--repeat-after` days. A share of questions is asked in a decide-first form: the person picks before the layers' flags appear, then may revise. The flags give the claim, category, confidence, measure and each layer's call in rank order, but never a layer's name, so the person weighs the evidence and not which layer spoke. The `batch` line holds the id map; the page text is hashed so the file can be checked later.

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

## The pytest plugin

`ai_output_evals.pytest_reviews` turns the results of a test suite into a review layer, so its failures sit in the same report as the other layers. Load it by name, `pytest -p ai_output_evals.pytest_reviews --review-records DIR --review-config FILE`. The package registers no entry point, so a project that installs it loads the plugin only where it says so. Without `--review-records` the plugin does nothing. Put the config file and the records folder outside the repository under test; the records folder must also be outside every git work tree, except one the setup names by `records_repo`; the plugin applies the same rule to the folder's existing `records.jsonl` when pytest starts.

The folder needs a `setup` and a `wave` line first, since the plugin writes only the review and its findings. The config file is a JSON object:

| Key | Meaning |
| :--- | :--- |
| `wave`, `layer`, `variant`, `subject`, `round`, `model`, `settings` | The fields of the `review` line, as the wave's variant fixes them |
| `commit`, or `base_commit` with `tree` | The state the tests ran against. Left out, the plugin takes `git rev-parse HEAD` in pytest's rootdir, but only when no tracked file has changes (`git status --porcelain --untracked-files=no` prints nothing); with changes, or outside a git work tree, it stops with a usage error. A `commit` in the config is always kept |
| `arm`, `rerun`, `reconstructed`, `prompt_sha256`, `prompt_file`, `inputs` and the condition fields | Optional, copied onto the review |
| `rules` | A list of rules: `match` (an fnmatch pattern over the node id, which starts at pytest's rootdir), `category`, and for each of `item`, `location` and `master` either a fixed value or `<field>_param`, the name of the test parameter that holds it. A rule may not set both for one field. The first rule that matches a test applies |

Any other key is refused, so a typo cannot drop a field. A test is matched when a rule matches it or it carries the marker `@pytest.mark.review(category=..., item=..., location=..., master=...)`, every key optional, on the test or on one `pytest.param`. The marker fills a field the config leaves unset, and where both set one the config wins. A mark on a `pytest.param` takes precedence over one on the function.

At the end of the session the plugin writes one `review` whose `scope` lists every item a matched test ran, passed or failed, and whose `covers` lists their categories, plus `masters` (the sorted master values of those items) whenever a test in `scope` names a master; then one `finding` for each failed call phase, with that parameter set's item, category, location and master, `confidence` null and `confidence_kind` `none`, the node id as `source` and the first line of the failure as `claim`. Not findings, but counted in the terminal summary: setup and teardown errors (the harness broke, not the item), `xfail` and a strict `xpass` (a known failure is the project's own list), and skips. An item whose only run was one of those is left out of `scope`, since no check looked at it.

The plugin refuses rather than guesses. A matched test whose category, item or location is unset by the config, the marker and the parameters stops the run at collection with a usage error (exit 4) naming the test, as does a config parameter the test lacks or a marker key it does not know. A run under pytest-xdist is refused too, because each worker would write its own review. If the records cannot be written (a `|` in an item, a wave the folder lacks), the run ends with exit code 3 and says why.

## The seed guard

A seed is a defect planted on purpose in a copy of real work. A seed that ships is the worst thing seeding can do, so `reviews seed-guard --seeds DIR [--rev REV] [--repo R]` reads what would ship and refuses it. By default it reads the staged index (the pre-commit case); with `--rev` it reads that commit or tag's tree (the release case). It runs one `git ls-files -s` or `git ls-tree -r` and one `git cat-file --batch`, hashes each file's content with SHA-256 and compares the hashes with the live seeds. It writes nothing. Inside a git hook it keeps the hook's environment, so it reads the index the commit is made from.

Each `seed` line has `files`: for every file the planting changed, its `path` and the SHA-256 of the whole file before and after planting (`before_sha256`, `after_sha256`). Both must be hashes of the content as git stores it, after any clean filter such as line-ending conversion, because the guard reads the index and not the work tree.

It refuses (exit 1, one line per seed id and path) when:

- any file at any path has a live seed's `after_sha256`, so a copied or renamed planted file is caught, and a cleared seed's planted content too;
- a seed's own path holds content that is neither its `before_sha256` nor its `after_sha256` and no `cleared` line names the seed, since a file edited after planting would otherwise hide a seed from a plain hash match;
- a seed's own path is absent and the seed is not cleared, since a rename followed by an edit would otherwise hide a seed.

A `cleared` line in the seeds folder (`seed`, `reason`) says the seed was taken out of the work. Exit 0 means clean; exit 2 means the guard cannot run (not a git repository, an unknown `REV`, an unreadable seeds folder).

## Example

An excerpt of a made-up folder (the wave and review lines are left out):

```jsonl
{"kind": "setup", "id": "s1", "layers": [{"name": "checks", "rank": 1, "confidence_kinds": ["none"]}, {"name": "reviewer", "rank": 2, "confidence_kinds": ["stated"]}], "categories": [{"name": "cat-1", "definition": "first kind", "threshold": "visible at a glance", "judgeable": true}], "paths_relative_to": ".", "item_form": "file path", "vocabulary_version": "v1", "location_form": "line", "seeds": false, "dataset": "pilot"}
{"kind": "finding", "id": "f1", "review": "r1", "item": "item-a", "category": "cat-1", "location": "x", "confidence": null, "confidence_kind": "none", "claim": "claim about item-a"}
{"kind": "judgment", "id": "j1", "review": "r2", "finding": "f1", "call": "drop", "reason": "not a defect", "confidence": 0.8, "confidence_kind": "stated"}
```

The writer adds `schema`, `at` and `key` (`item-a|cat-1|x`) to each line. With these lines `f1` is dropped by the `reviewer` layer, so it is in the population an audit draws from and a question about `item-a` can ask whether the drop was right.

Readers must ignore fields they do not know. An added optional field keeps the schema name; any other change gets a new name (D-003).
