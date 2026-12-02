# Run, baseline and outputs files keep their schema names
Status: Active · 2026-12-01

## Decision

Each file the package writes carries a schema name: the run, baseline and outputs files, listed in the contracts table in `ARCHITECTURE.md`. A name never changes meaning. An added optional field keeps the schema name, because readers look up only the fields they know: an older release reads the newer file and skips the field. Any other change of shape, such as a renamed, removed or retyped field or a new required one, gets a new schema name (the trailing number rises) and a reader for the old name, so files written earlier stay readable.

Today a reader accepts exactly one name per file and refuses any other with an error. Nothing converts or guesses. A new shape must therefore ship with its old-name reader in the same release.

## Why

Consumers commit baseline files and compare every new run against them, and kept outputs cannot be made again identically (ADR-0002). A file that a new release can no longer read forces a rebuild: new runs, and so time or money, and the old and new scores are no longer comparable.

Undoing this would make committed baselines unreadable, so their comparisons would need a rebuild that can cost money.

## What we gave up

- **Free format changes.** Every change other than an added optional field carries a reader for the old name, and readers pile up until one is dropped on purpose.
- **Strict field checks.** A reader cannot refuse fields it does not know, or an older release would fail on a file with an added optional field.
- **Silent tolerance of names.** An unknown name is refused, not guessed at, so a consumer on an old release meets an error when it reads a newer file.

## Revisit if

Old-name readers cost more to keep than a rebuild of every consumer's baselines, or the files move to a format with its own versioning.
