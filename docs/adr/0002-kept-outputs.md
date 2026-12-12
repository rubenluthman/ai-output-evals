# Baselines can keep their outputs in a separate opt-in file
Status: Active · 2026-11-28

## Decision

`baseline --keep-outputs FILE` writes the outputs of a run (note, answers, transcript, with provenance) to a separate file of schema `ai-output-evals-outputs-1`. The baseline records the file's name and SHA-256 under `outputs`. `rescore` scores those outputs again with the installed scorers and writes an ordinary run file. It refuses an entry whose case no longer matches the `input_sha256` in its provenance, and, given `--baseline`, an outputs file whose hash differs from the baseline's record. It runs no program and reads no key.

The flag is opt-in. Without it a baseline holds scores only. The outputs stay out of the baseline file.

## Why

A scorer changes during a long study. Without the outputs, the only way to get comparable numbers is to run the program again, which costs time or money, and the new outputs may differ, so the new baseline mixes a changed scorer with changed outputs. Scores from before and after the change then cannot be compared. With the outputs, a change means scoring the same text again: seconds, no model, and old and new scores describe identical outputs.

The file is separate and opt-in because outputs can be private, and a baseline of real recordings must never pick them up by default. A separate file can be left out of a repository on its own, and keeps the baseline diff small.

Undoing this would lose data: kept outputs cannot be made again identically.

## What we gave up

- **A smaller baseline.** A consumer that keeps outputs commits a larger file, or has to store it somewhere else on purpose.
- **Automatic rescoring in the release gate.** The gate reads source at a tag without importing it, and scoring needs the package installed at that tag. The consumer's own step runs `rescore`.
- **Enforcement of one release per study.** The package cannot know what a study is; the rule is written in `docs/running.md` ("Comparing over time").

## Revisit if

Outputs grow too large to keep next to a baseline, or a consumer needs to keep private outputs in a form the file cannot express.
