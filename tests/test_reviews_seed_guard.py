"""The seed guard: refuse a commit or release that holds planted content.

Every test makes a throwaway git repository and a seeds folder. Files, seeds and ids are made up.
"""

import os
import subprocess

import pytest

from ai_output_evals import cli, reviews
from test_reviews_support import sha

BEFORE, AFTER = "plain content\n", "planted content\n"


@pytest.fixture(autouse=True)
def clean_git_environment(monkeypatch):
    # A commit hook sets GIT_INDEX_FILE and friends; the throwaway repository must not inherit them.
    for name in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(name)


def git(repo, *args, data=None):
    r = subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=", "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                       input=data, capture_output=True, text=True, check=True)
    return r.stdout


def write(repo, name, text):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)


def commit(repo, message="c"):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    write(r, "alpha.txt", BEFORE)
    write(r, "other.txt", "unrelated\n")
    commit(r, "first")
    return r


def make_seeds(tmp_path, seeds=(("s1", "alpha.txt"),), cleared=()):
    folder = tmp_path / "seeds"
    for sid, path in seeds:
        reviews.append(folder, {"kind": "seed", "id": sid, "wave": "w1", "item": f"item-{sid}", "seed_kind": "defect",
                                "category": "cat-1", "location": "x", "size_class": "small",
                                "files": [{"path": path, "before_sha256": sha(BEFORE), "after_sha256": sha(AFTER)}]})
    for cid, sid in cleared:
        reviews.append(folder, {"kind": "cleared", "id": cid, "seed": sid, "reason": "planting undone"})
    return folder


def guard(seeds, repo, rev=None):
    return reviews.seed_guard(seeds, repo, rev)


def test_a_repository_without_planted_content_is_clean(tmp_path, repo):
    assert guard(make_seeds(tmp_path), repo) == []


def test_a_staged_planted_file_is_refused_and_passes_once_reverted(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    write(repo, "alpha.txt", AFTER)
    git(repo, "add", "alpha.txt")
    assert guard(seeds, repo) == [("s1", "alpha.txt", "holds planted content")]  # HEAD still holds the original
    git(repo, "restore", "--staged", "--worktree", "alpha.txt")
    assert guard(seeds, repo) == []


def test_the_index_is_read_not_head_and_not_the_work_tree(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    write(repo, "alpha.txt", AFTER)
    commit(repo, "plant")  # HEAD holds the planted file
    write(repo, "alpha.txt", BEFORE)
    git(repo, "add", "alpha.txt")  # the index holds the original again
    assert guard(seeds, repo) == []
    write(repo, "alpha.txt", AFTER)  # only the work tree is planted; it is not staged
    assert guard(seeds, repo) == []


def test_the_planted_content_copied_to_another_path_is_refused(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    write(repo, "copy/renamed.txt", AFTER)
    git(repo, "add", "-A")
    assert guard(seeds, repo) == [("s1", "copy/renamed.txt", "holds planted content")]


def test_a_planted_file_edited_afterwards_is_refused_until_a_cleared_record_exists(tmp_path, repo):
    write(repo, "alpha.txt", AFTER + "edited\n")
    git(repo, "add", "alpha.txt")
    assert guard(make_seeds(tmp_path), repo) == [("s1", "alpha.txt", "holds neither the original nor the planted content")]
    assert guard(make_seeds(tmp_path / "again", cleared=[("c1", "s1")]), repo) == []


def test_a_cleared_seed_s_planted_content_is_still_refused(tmp_path, repo):
    seeds = make_seeds(tmp_path, cleared=[("c1", "s1")])
    write(repo, "alpha.txt", AFTER)
    git(repo, "add", "alpha.txt")
    assert guard(seeds, repo) == [("s1", "alpha.txt", "holds planted content")]


def test_a_seed_path_that_is_gone_is_refused_unless_the_seed_is_cleared(tmp_path, repo):
    git(repo, "rm", "-q", "alpha.txt")
    assert guard(make_seeds(tmp_path), repo) == [("s1", "alpha.txt", "path is absent")]
    assert guard(make_seeds(tmp_path / "again", cleared=[("c1", "s1")]), repo) == []


def test_a_rename_followed_by_an_edit_does_not_hide_a_seed(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    write(repo, "alpha.txt", AFTER)
    commit(repo, "plant")
    git(repo, "mv", "alpha.txt", "moved.txt")
    write(repo, "moved.txt", AFTER + "edited\n")
    git(repo, "add", "-A")
    assert [p for _, p, _ in guard(seeds, repo)] == ["alpha.txt"]


def test_a_mode_change_does_not_hide_planted_content(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    write(repo, "alpha.txt", AFTER)
    os.chmod(repo / "alpha.txt", 0o755)
    git(repo, "add", "alpha.txt")
    assert guard(seeds, repo) == [("s1", "alpha.txt", "holds planted content")]


def test_a_submodule_entry_has_no_content_and_is_left_out(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},sub")
    assert guard(seeds, repo) == []
    assert guard(seeds, repo, git(repo, "write-tree").strip()) == []


def test_rev_reads_that_tree_while_the_index_is_clean(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    write(repo, "alpha.txt", AFTER)
    commit(repo, "plant")
    git(repo, "tag", "-a", "-m", "release", "v-test")
    write(repo, "alpha.txt", BEFORE)
    commit(repo, "undo")
    assert guard(seeds, repo) == []
    assert guard(seeds, repo, "v-test") == [("s1", "alpha.txt", "holds planted content")]
    assert guard(seeds, repo, "HEAD") == []


def test_it_cannot_run_outside_a_repository_with_an_unknown_rev_or_without_a_seeds_folder(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    with pytest.raises(reviews.ReviewsError):
        guard(seeds, repo, "no-such-rev")
    with pytest.raises(reviews.ReviewsError):
        guard(seeds, tmp_path)
    with pytest.raises(reviews.ReviewsError):
        guard(tmp_path / "missing", repo)


def test_the_guard_starts_two_git_processes_however_many_files_there_are(tmp_path, repo, monkeypatch):
    for i in range(60):
        write(repo, f"dir/file-{i}.txt", f"content {i}\n")
    git(repo, "add", "-A")
    seeds = make_seeds(tmp_path)
    calls = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a[0]) or real(*a, **k))
    assert guard(seeds, repo) == []
    assert len(calls) == 2


def test_the_guard_writes_nothing(tmp_path, repo):
    seeds = make_seeds(tmp_path)
    write(repo, "alpha.txt", AFTER)
    git(repo, "add", "alpha.txt")
    before = (git(repo, "status", "--porcelain"), (seeds / "seeds.jsonl").read_bytes(), sorted(p.name for p in repo.iterdir()))
    guard(seeds, repo)
    assert (git(repo, "status", "--porcelain"), (seeds / "seeds.jsonl").read_bytes(), sorted(p.name for p in repo.iterdir())) == before


def test_the_command_exits_0_when_clean_1_listing_each_seed_and_path_and_2_when_it_cannot_run(tmp_path, repo, capsys, monkeypatch):
    seeds = make_seeds(tmp_path)
    monkeypatch.chdir(repo)
    assert cli.main(["reviews", "seed-guard", "--seeds", str(seeds)]) == 0
    write(repo, "alpha.txt", AFTER)
    git(repo, "add", "alpha.txt")
    capsys.readouterr()
    assert cli.main(["reviews", "seed-guard", "--seeds", str(seeds)]) == 1
    assert "seed s1: alpha.txt holds planted content" in capsys.readouterr().out
    assert cli.main(["reviews", "seed-guard", "--seeds", str(seeds), "--rev", "no-such-rev"]) == 2
    assert cli.main(["reviews", "seed-guard", "--seeds", str(tmp_path / "missing")]) == 2
