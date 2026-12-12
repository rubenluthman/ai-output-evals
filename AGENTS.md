# AGENTS.md

Deterministic scorers, a command runner and a baseline diff for AI output, as an extension for Inspect AI. Python 3.13 or newer, managed with `uv`. The scorers in `src/ai_output_evals/scorers.py` have no dependencies; Inspect is an optional extra.

- Run `scripts/install-hooks.sh` once after cloning. Verify with `./scripts/verify_commit.sh` (needs `uv`, `vale`, `gitleaks`). It runs the tests, then the shared commit checks at the release pinned in `.commit-checks.json`: links, house style, decision records, version guard and the secret, home-path, email and private-name scans. Run `scripts/install-hooks.sh` once after cloning. Never copy a generic check into the script.
- A scorer's version changes whenever its definition changes (ADR-0004). Update `docs/scorers.md` and the expected scores in `examples/` in the same commit.
- Expected scores in `examples/*/expected.json` are worked out by hand. Never regenerate them from program output.
- Run, baseline and outputs files keep their schema names (ADR-0003): an added optional field keeps the name; any other shape change gets a new name and a reader for the old one. Readers must ignore fields they do not know.
- The money guard (`src/ai_output_evals/guard.py`, ADR-0001) must keep programs keyless by default. Do not add a way to skip the typed confirmation.
- Add words to the prose rules by releasing the shared house-style package, not by an inline list here.
- This repository is public. Never put a private project name, a person's name, a school or course name, a research topic, a home path or an email address in any file, commit message or tag. Private words belong in a local list outside the repository, which the check reads.
- Use the GitHub noreply address for commits. Tags are immutable.
- Releases reach consumers through the shared commit-checks roll-out; never edit a consumer or file an item there. Never run a consumer's evaluation as part of a release: runs are the consumer's own step, and some cost money.
