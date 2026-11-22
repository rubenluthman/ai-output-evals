#!/usr/bin/env bash
# Verification for ai-output-evals: the tests, then the shared commit checks (links, house style, secrets, paths,
# emails, private names, decision records, version guard, hooks).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

fail() { echo "FAIL: $*" >&2; exit 1; }

command -v uv >/dev/null || fail "uv is not installed: brew install uv"

echo "1. Tests..."
uv run --frozen pytest -q || fail "tests failed"

echo "2. Shared commit checks..."
scripts/commit-checks verify || fail "commit checks failed"

echo "Verification passed."
