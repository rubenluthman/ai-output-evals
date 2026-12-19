# Review records are an append-only file with a blind question page
Status: Active · 2026-12-18

## Decision

A layered review keeps its records in one append-only JSON Lines file (`ai-output-evals-review-1`), written and checked by `ai-output-evals reviews`. Nothing is edited: a correction is a new line with `supersedes`. The person who decides a sample sees a page of opaque question ids with the item and place only, never the layer, call, confidence or claim. Where a question shows the layers' flags, it still never names a layer. Audit draws are seeded and recorded, and a repeat of some earlier answers is asked after a delay. The format, commands and rules are in [docs/reviews.md](../reviews.md), the code in `src/ai_output_evals/reviews.py`.

## Why

A figure about a review, such as how many dropped findings were real, is only worth quoting if anyone can recount it from the file. An append-only log with a checker allows that; a table that is edited cannot show what it said before. A page that shows what a layer thought pulls the person toward it, so the page hides it and a share of questions is asked both ways to measure the pull. A repeated question shows how steady the person's own answers are.

Undoing this would break something people rely on: figures already quoted from these records could no longer be recounted.

## What we gave up

- **Edits.** A wrong line stays in the file and is replaced by a later one; a reader must follow `supersedes`.
- **Speed.** Every append checks the whole file and holds a lock.
- **A database.** Records are read in full each time; a very large review would need an index.

## Revisit if

A review grows past what reading the whole file takes in seconds, or the page needs a form that the opaque ids cannot express.
