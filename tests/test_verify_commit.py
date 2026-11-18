"""The public-ready scan must fail on planted fakes and fail closed when something is missing."""

import subprocess
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_commit.sh"


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "1+someone@users.noreply.github.com")
    git(tmp_path, "config", "user.name", "Someone")
    (tmp_path / ".git" / "info").mkdir(exist_ok=True)
    (tmp_path / ".git" / "info" / "facit-private-words").write_text("# words\nsecretproject\n")
    (tmp_path / "clean.md").write_text("Nothing to see here.\n")
    git(tmp_path, "add", "clean.md")
    return tmp_path


def run(repo, *args):
    return subprocess.run([str(SCRIPT), *args], cwd=repo, capture_output=True, text=True)


def plant(repo, name, text, stage=True):
    (repo / name).write_text(text)
    if stage:
        git(repo, "add", name)


def test_clean_repo_passes(repo):
    assert run(repo, "--scan").returncode == 0


# The fakes are built from pieces so this file does not itself look like a secret or a path.
FAKES = {
    "anthropic key": "key = " + "sk-" + "ant-" + "a" * 30,
    "openai key": "sk-" + "proj-" + "abcDEF_123-" + "x" * 20,
    "github token": "ghp" + "_" + "A" * 36,
    "aws key": "AK" + "IA" + "B" * 16,
    "private key header": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "home path": "see /Us" + "ers/someone/project",
    "tilde path": "cd ~/Devel" + "oper/x",
    "email": "mail someone" + "@" + "gmail.com",
    "private word": "this is about SecretProject today",
}


@pytest.mark.parametrize("what", FAKES)
def test_planted_fakes_fail_when_staged(repo, what):
    plant(repo, "bad.md", FAKES[what] + "\n")
    r = run(repo, "--scan")
    assert r.returncode != 0, r.stdout + r.stderr


@pytest.mark.parametrize("what", ["home path", "email", "private word"])
def test_planted_fakes_fail_when_untracked(repo, what):
    plant(repo, "bad.md", FAKES[what] + "\n", stage=False)
    assert run(repo, "--scan").returncode != 0


def test_staged_then_deleted_from_disk_still_fails(repo):
    plant(repo, "bad.md", FAKES["aws key"] + "\n")
    (repo / "bad.md").unlink()  # still in the index
    assert run(repo, "--scan").returncode != 0


def test_a_single_match_among_many_files_fails(repo):
    for i in range(300):
        (repo / f"f{i}.md").write_text("fine\n")
    (repo / "f150.md").write_text(FAKES["github token"] + "\n")
    git(repo, "add", *[f"f{i}.md" for i in range(300)])
    assert run(repo, "--scan").returncode != 0


def test_noreply_and_example_addresses_are_allowed(repo):
    plant(repo, "ok.md", "1+me@users.noreply.github.com and a@example.com\n")
    assert run(repo, "--scan").returncode == 0


def test_missing_word_list_fails_closed(repo):
    (repo / ".git" / "info" / "facit-private-words").unlink()
    r = run(repo, "--scan")
    assert r.returncode != 0 and "word list missing" in r.stderr


def test_commit_message_scan(repo, tmp_path):
    ok = tmp_path / "ok.txt"
    ok.write_text("fix(scorers): count names once\n")
    assert run(repo, "--message", str(ok)).returncode == 0
    for what in ("email", "home path", "private word", "github token"):
        bad = tmp_path / "bad.txt"
        bad.write_text(f"fix: x\n\n{FAKES[what]}\n")
        assert run(repo, "--message", str(bad)).returncode != 0, what


def test_history_scan_checks_messages_authors_and_tags(repo):
    git(repo, "commit", "-q", "-m", "feat: first")
    assert run(repo, "--history").returncode == 0
    git(repo, "tag", "-a", "v0", "-m", "release about secretproject")
    assert run(repo, "--history").returncode != 0
    git(repo, "tag", "-d", "v0")
    git(repo, "-c", "user.email=me" + "@" + "gmail.com", "commit", "-q", "--allow-empty", "-m", "feat: second")
    assert run(repo, "--history").returncode != 0


def test_empty_word_list_is_fine(repo):
    (repo / ".git" / "info" / "facit-private-words").write_text("")
    assert run(repo, "--scan").returncode == 0


def test_antigravity_trailer_passes_the_message_scan(repo, tmp_path):
    msg = tmp_path / "trailer.txt"
    msg.write_text("docs(roadmap): add idea\n\nCo-Authored-By: Antigravity (Gemini) <noreply@" + "google.com>\n")
    assert run(repo, "--message", str(msg)).returncode == 0
    other = tmp_path / "other.txt"
    other.write_text("docs: x\n\nCo-Authored-By: Someone <someone@" + "google.com>\n")
    assert run(repo, "--message", str(other)).returncode != 0
