#!/usr/bin/env bash
# Verification for ai-output-evals: the tests, then the shared commit checks (links, house style, secrets, paths,
# emails, private names, decision records, version guard, hooks).
main() {
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

fail() { echo "FAIL: $*" >&2; exit 1; }

command -v uv >/dev/null || fail "uv is not installed: brew install uv"
# A machine-wide lock for memory-heavy jobs, if `heavy-run` is installed; otherwise run directly (CI, other computers).
heavy() { if command -v heavy-run >/dev/null 2>&1; then heavy-run "$@"; else "$@"; fi; }

# Docs are files no build or test reads (`docs_only` in .commit-checks.json).
if scripts/commit-checks docs-only; then
  echo "1. Skipping the tests: docs-only change."
else
  echo "1. Tests..."
  heavy uv run --frozen pytest -q || fail "tests failed"
fi

echo "2. Shared commit checks..."
scripts/commit-checks verify || fail "commit checks failed"

echo "Verification passed."
}
main "$@"; exit
