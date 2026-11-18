# AGENTS.md

Deterministic scorers, a command runner and a baseline diff for AI output, as an extension for Inspect AI. Python 3.13 or newer, managed with `uv`. The scorers in `src/facit/scorers.py` have no dependencies; Inspect is an optional extra.

- Verify with `./scripts/verify_commit.sh` (needs `uv`, `vale`). It runs the tests, checks relative Markdown links, runs the house style check and scans for secrets, home paths and email addresses.
- Install the hook once: `git config core.hooksPath .githooks`.
- A scorer's version changes whenever its definition changes. Update `docs/scorers.md` and the expected scores in `examples/` in the same commit.
- Expected scores in `examples/*/expected.json` are worked out by hand. Never regenerate them from program output.
- The money guard (`src/facit/guard.py`, ADR-0001) must keep programs keyless by default. Do not add a way to skip the typed confirmation.
- Add words to the prose rules by releasing the shared house-style package, not by an inline list here.
- This repository is written to be made public. Never put a private project name, a person's name, a school or course name, a research topic, a home path or an email address in any file, commit message or tag. Private words belong in a local list outside the repository, which the check reads.
- Use the GitHub noreply address for commits. Tags are immutable.
