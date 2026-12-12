# Held-out cases run apart, with their own baseline
Status: Active · 2026-12-08

## Decision

A case can be marked held out in its `case.json`; every other case is an everyday case. A run covers one set: the everyday cases by default, the held-out cases only when asked. Each set has its own baseline, every run, baseline and outputs file records its set, and `compare` refuses to compare files of different sets. A case that moved to the other set is reported as moved, not missing, and its kept outputs are left out of a rescore instead of refused. The field, the flag and the file fields are described in `docs/cases.md` ("Held-out cases") and the contracts table in `ARCHITECTURE.md`.

## Why

The held-out set exists to test a program on cases it was never tuned against. Any score from it seen during tuning can be tuned against, and then the case is no longer held out. So the default run must not show held-out scores, and a held-out check is a separate step before a release.

One baseline for both sets would have to come from a run of both. Every intended prompt change rebuilds the baseline, so each would run the held-out cases as well, costing time or money and showing their scores during tuning. Two baselines that each name their set keep the runs apart, and the recorded set stops a comparison from mixing them.

A case moves between sets by editing its `case.json`, which changes that file's hash. Without the moved status, the first held-out check after a planned move would fail as a missing case, and `rescore` would refuse the moved case's kept outputs.

Undoing this would break something people rely on: a consumer's held-out baseline would be compared with everyday runs, and held-out scores would reach the tuning they are kept from.

## What we gave up

- **One check before a release.** A release check is two runs and two comparisons, everyday and held-out.
- **One baseline file.** A consumer that uses held-out cases keeps two baselines, and two outputs files if it keeps outputs.
- **Protection on older releases.** A release before the field ignores it and runs held-out cases with the everyday ones.

## Revisit if

Consumers want more than two sets, or a held-out check becomes cheap enough to run at every change without its scores reaching the tuning.
