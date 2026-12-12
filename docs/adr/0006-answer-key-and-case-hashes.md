# The answer key stays outside the case hash, and `compare` marks a changed case
Status: Active · 2026-12-08

## Decision

A case's accepted answers live in their own optional file, `answer_key.json`, beside `case.json`. The file is not part of the case's `input_sha256`; its own SHA-256 is recorded on each run row (`answer_key_sha256`). The `questions` score checks an answer against the key, and the program must not read the file. `compare` marks a worse or better score `case changed since the baseline` when the case files or the key differ from the baseline's, using a fingerprint of both hashes kept in the baseline as `case_hashes`; the mark leaves the exit code alone, as for a changed prompt. Formats are in `docs/cases.md` ("Case folder format") and `docs/running.md` ("Program contract", "Output") and `ARCHITECTURE.md`; the score is in `docs/scorers.md`.

## Why

Kept outputs can be scored again only while a case's `input_sha256` matches (ADR-0002). A key edit is the most common change to a case after reading outputs, for example accepting "Ullmann" alone. With the key in `case.json`, each such edit would refuse every kept output and force a new run, which costs money for a paid run. A separate file lets `rescore` apply a corrected key in seconds. A key in `case.json` would also sit in the program's hands, since the program reads that file for its questions.

The price is that a rescore with an edited key changes scores of unchanged outputs, and an edited `case.json` already changed scores without any warning. Marking the change in `compare` tells a reader that the case moved, not the program. ADR-0003 allows the added optional fields.

Undoing this would break something people rely on: kept outputs of paid runs could no longer be scored again after a key edit, and a score change from an edited case would again look like a program change.

## What we gave up

- **A key that changes silently.** The key is outside `input_sha256`, so only the new mark in `compare` and `answer_key_sha256` show an edit.
- **Marks on old baselines.** A baseline without `case_hashes` marks nothing until it is rebuilt.

## Revisit if

Case files gain more parts that are edited after outputs are kept, or a consumer wants a changed case to fail a comparison instead of only being marked.
