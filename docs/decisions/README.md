# Decision records

A record has `Status: Active · Date` and the headings Decision, Why, What we gave up, Revisit if. Edit it in place when the decision changes.

## Index

| # | Title | Status |
| --- | --- | --- |
| [001](001-money-guard.md) | Programs run without API keys unless a paid run is confirmed | Active |
| [002](002-kept-outputs.md) | Baselines can keep their outputs in a separate opt-in file | Active |
| [003](003-file-schema-names.md) | Run, baseline and outputs files keep their schema names | Active |
| [004](004-scorer-versions.md) | A scorer's version changes whenever its definition changes | Active |
| [005](005-held-out-cases.md) | Held-out cases run apart, with their own baseline | Active |
| [006](006-answer-key-and-case-hashes.md) | The answer key stays outside the case hash, and `compare` marks a changed case | Active |
| [007](007-shuffle-test-verdict.md) | `compare` judges each score once over all cases with a shuffle test | Active |
| [008](008-pick-metrics.md) | A model that picks one answer is scored by its own command, over all rows | Active |
| [009](009-layered-review-records.md) | Review records are an append-only file with a blind question page | Active |
