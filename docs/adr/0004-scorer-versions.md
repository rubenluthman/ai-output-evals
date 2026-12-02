# A scorer's version changes whenever its definition changes
Status: Active · 2026-12-02

## Decision

Every scorer carries a version, and any change to what it computes raises that version. `compare` refuses a run whose scorer versions differ from the baseline's, so numbers from two definitions are never set side by side. The rule and the files a change must update are in `AGENTS.md`; the check is in `src/ai_output_evals/compare.py`.

## Why

Consumers commit baselines and compare every new run against them by scorer version. If a definition changed under the same version, the comparison would report a program change that is really a scorer change, and no one would know the old numbers no longer mean the same thing. A raised version makes the mismatch an error, and the consumer then rescores kept outputs (ADR-0002) or rebuilds the baseline, which means new runs that can cost money.

Undoing this would cost money: a consumer would act on false changes, and a baseline found to mix definitions later has to be rebuilt with new runs.

## What we gave up

- **Quiet fixes.** Even a bug fix in a scorer raises its version and forces every consumer that compares against it to rescore or rebuild.
- **Comparison across versions.** A run scored with a newer version cannot be compared against an older baseline at all, even where the change touches few cases.

## Revisit if

Scorers gain a way to tell which cases a definition change affects, so a baseline can be updated in part.
