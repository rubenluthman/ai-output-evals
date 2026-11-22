# AGENTS.md

Deterministic scorers, a command runner and a baseline diff for AI output, as an extension for Inspect AI. Python 3.13 or newer, managed with `uv`. The scorers in `src/ai_output_evals/scorers.py` have no dependencies; Inspect is an optional extra.

- Verify with `./scripts/verify_commit.sh` (needs `uv`, `vale`, `gitleaks`). It runs the tests, then the shared commit checks at the release pinned in `.commit-checks.json`: links, house style, decision records, version guard and the secret, home-path, email and private-name scans. Run `scripts/install-hooks.sh` once after cloning. Never copy a generic check into the script.
- Install the hook once: `git config core.hooksPath .githooks`.
- A scorer's version changes whenever its definition changes. Update `docs/scorers.md` and the expected scores in `examples/` in the same commit.
- Expected scores in `examples/*/expected.json` are worked out by hand. Never regenerate them from program output.
- The money guard (`src/ai_output_evals/guard.py`, ADR-0001) must keep programs keyless by default. Do not add a way to skip the typed confirmation.
- Add words to the prose rules by releasing the shared house-style package, not by an inline list here.
- This repository is written to be made public. Never put a private project name, a person's name, a school or course name, a research topic, a home path or an email address in any file, commit message or tag. Private words belong in a local list outside the repository, which the check reads.
- Use the GitHub noreply address for commits. Tags are immutable.
- Consumers pin a release tag and are updated by hand; their list lives outside this repository. After tagging a release, add a roadmap item to each consumer that names the tag, what it must change, and whether its baseline must be rebuilt because a scorer version changed. Never run a consumer's evaluation as part of a release: runs are the consumer's own step, and some cost money.
