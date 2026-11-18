#!/usr/bin/env bash
# Verification for facit. Usage:
#   ./scripts/verify_commit.sh                 full check (tests, links, house style, scans)
#   ./scripts/verify_commit.sh --message FILE  scan one commit message (the commit-msg hook uses this)
#   ./scripts/verify_commit.sh --scan          only the secret, path, email and private word scan of files
#   ./scripts/verify_commit.sh --history       scan every commit message, author address and tag message
# Every scan fails closed: an error, a missing tool or a missing file is a failure, never a pass.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

fail() { echo "FAIL: $*" >&2; exit 1; }

# Private words live outside the repository so the check leaves no trace in it.
# One case-insensitive extended regular expression per line; blank lines and lines starting with # are ignored.
words_file="$(git rev-parse --git-path info/facit-private-words)"
words=()
init_words() { # fills the words array in this shell, so a missing file stops the whole script
  [ -f "$words_file" ] || fail "private word list missing: create $words_file (it may be empty)"
  words=()
  local line
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ""|"#"*) continue ;; esac
    words+=("$line")
  done < "$words_file"
}

# Each pattern uses a bracket where its own source would otherwise match itself.
email_re='[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+([.][A-Za-z0-9-]+)*[.][A-Za-z]{2,}'
email_ok_re='(users[.]noreply[.]github[.]com|@example[.](com|org)|noreply@anthropic[.]com|noreply@google[.]com)'
secret_patterns=(
  -e '-----BEGIN ([A-Z]+ )*PRIVATE KEY-----'
  -e 'AKIA[0-9A-Z]{16}'
  -e '(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}'
  -e 'github_pat_[A-Za-z0-9_]{22,}'
  -e 'sk-(ant-|proj-)?[A-Za-z0-9_-]{20,}'
  -e 'sk_live_[A-Za-z0-9]{16,}'
  -e 'AIza[0-9A-Za-z_-]{35}'
  -e 'xox[abprs]-[A-Za-z0-9-]{10,}'
  -e 'npm_[A-Za-z0-9]{36}'
  -e '(api[_-]?key|secret|token|password)[A-Za-z_]*["'\'']?[[:space:]]*[:=][[:space:]]*["'\''][^"'\''[:space:]]{12,}["'\'']'
)
path_patterns=(-e '/Use[r]s/' -e '/hom[e]/[a-z]' -e '~/Develope[r]' -e '/priva[t]e/var/')

# git grep: exit 0 = match, 1 = no match, anything else = error (fail closed).
scan() { # scan DESCRIPTION [git grep args...]
  local what="$1"; shift
  local out rc=0
  out="$(git grep -I -n -E "$@" 2>&1)" || rc=$?
  if [ "$rc" -eq 0 ]; then echo "$out" >&2; fail "$what"; fi
  [ "$rc" -eq 1 ] || fail "scan error ($what): $out"
}

scan_files() {
  # Staged content and the working tree (tracked and untracked but not ignored), so neither a staged-then-deleted
  # secret nor an unstaged one slips through.
  init_words
  local mode w
  for mode in --cached --untracked; do
    scan "secret pattern found" "$mode" "${secret_patterns[@]}" -- . ':!uv.lock'
    scan "home path found" "$mode" "${path_patterns[@]}" -- . ':!scripts/verify_commit.sh'
    local hits rc=0
    hits="$(git grep -I -n -o -E "$mode" -e "$email_re" -- . ':!uv.lock' 2>&1)" || rc=$?
    if [ "$rc" -gt 1 ]; then fail "scan error (email): $hits"; fi
    if [ "$rc" -eq 0 ] && echo "$hits" | grep -v -E "$email_ok_re" >&2; then fail "email address found"; fi
    for w in ${words[@]+"${words[@]}"}; do
      scan "private word found: $w" -i "$mode" -e "$w" -- .
    done
  done
}

scan_message() { # scan_message FILE
  local f="$1"
  if grep -n -E "${secret_patterns[@]}" "$f" >/dev/null 2>&1; then fail "secret pattern in commit message"; fi
  if grep -n -E "${path_patterns[@]}" "$f" >/dev/null 2>&1; then fail "home path in commit message"; fi
  if grep -o -E "$email_re" "$f" | grep -v -E "$email_ok_re" >&2; then fail "email address in commit message"; fi
  init_words
  local w
  for w in ${words[@]+"${words[@]}"}; do
    if grep -q -i -E -e "$w" "$f"; then fail "private word in commit message: $w"; fi
  done
}

scan_history() {
  local tmp; tmp="$(mktemp)"
  git log --all --format='%H%n%an <%ae>%n%cn <%ce>%n%B' > "$tmp" 2>/dev/null || true
  git for-each-ref --format='%(refname)%n%(contents)%n%(taggername) %(taggeremail)' refs/tags >> "$tmp"
  scan_message "$tmp"
  rm -f "$tmp"
  if git log --all --format='%ae%n%ce' | sort -u | grep -v -E 'users[.]noreply[.]github[.]com$' | grep . >&2; then
    fail "commit or author address is not the GitHub noreply address"
  fi
}

if [ "${1:-}" = "--message" ]; then
  [ -n "${2:-}" ] && [ -f "$2" ] || fail "--message needs a file"
  scan_message "$2"
  echo "commit message ok"
  exit 0
fi
if [ "${1:-}" = "--scan" ]; then
  scan_files
  echo "scan ok"
  exit 0
fi
if [ "${1:-}" = "--history" ]; then
  scan_history
  echo "history ok"
  exit 0
fi

echo "0. Hook is installed..."
[ "$(git config core.hooksPath || true)" = ".githooks" ] || fail "run: git config core.hooksPath .githooks"

command -v uv >/dev/null || fail "uv is not installed: brew install uv"

echo "1. Tests..."
uv run --frozen pytest -q || fail "tests failed"

echo "2. Markdown links..."
python3 - <<'PY' || fail "Markdown link check failed"
import os, re, subprocess, sys
files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "*.md"],
                       capture_output=True, text=True, check=True).stdout.split()
bad = False
for f in files:
    if not os.path.exists(f):
        continue
    text = open(f, encoding="utf-8").read()
    for link in re.findall(r"\]\(([^)\s]+)\)", text):
        t = link.split("#")[0]
        if not t or re.match(r"(https?:|mailto:)", t):
            continue
        if not os.path.exists(os.path.normpath(os.path.join(os.path.dirname(f), t))):
            print(f"broken link in {f}: {link}", file=sys.stderr)
            bad = True
sys.exit(1 if bad else 0)
PY

echo "3. House style (Vale)..."
command -v vale >/dev/null || fail "vale is not installed: brew install vale"
pin="$(grep '^Packages' .vale.ini)"
if [ "$(cat .vale/styles/HouseStyle/.pin 2>/dev/null)" != "$pin" ]; then
  vale sync >/dev/null || fail "vale sync failed: the house-style package needs network access once per pinned release"
  printf '%s\n' "$pin" > .vale/styles/HouseStyle/.pin
fi
prose=()
while IFS= read -r f; do [ -f "$f" ] && prose+=("$f"); done < <(git ls-files --cached --others --exclude-standard -- '*.md' '*.py' ':!examples/**')
vale --output=line "${prose[@]}" >&2 || fail "house style check failed"

echo "4. Secrets, home paths, email addresses and private words..."
scan_files

echo "5. Commit history and tags..."
if git rev-parse --verify -q HEAD >/dev/null; then scan_history; fi

echo "Verification passed."
