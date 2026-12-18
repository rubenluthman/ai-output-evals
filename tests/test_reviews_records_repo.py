"""Records inside one named git repository: the rule of `append` on throwaway repositories.

Every folder, id and name is made up. A repository's root commit is its first commit; a record's
``records_repo`` names it."""

import os
import subprocess

import pytest
from test_reviews_support import SHA0, finding, lines, review_record, setup_record, sha, wave_record

from ai_output_evals import reviews


@pytest.fixture(autouse=True)
def clean_git_environment(monkeypatch):
    for name in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(name)


def make_repo(path, commit=True):
    path.mkdir(parents=True, exist_ok=True)
    def git(*a):
        return subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=nobody", "-c", "core.hooksPath=", "-c", "commit.gpgsign=false", *a],
                              check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    if not commit:
        return None
    (path / "keep.txt").write_text(str(path))  # unlike content, so two repositories never share a root commit
    git("add", "-A")
    git("commit", "-q", "-m", "first")
    return git("rev-list", "--max-parents=0", "HEAD")


def seed_record(**extra):
    return {"kind": "seed", "id": "s0", "wave": "w1", "item": "item-s", "seed_kind": "defect", "category": "cat-1",
            "location": "x", "size_class": "small", "files": [{"path": "a.txt", "before_sha256": SHA0, "after_sha256": sha("x")}], **extra}


def test_a_setup_naming_the_root_commit_is_written_inside_it_and_later_records_need_no_name(tmp_path):
    root = make_repo(tmp_path / "store")
    folder = tmp_path / "store" / "data"
    reviews.append(folder, setup_record(tmp_path, records_repo=root))
    reviews.append(folder, wave_record())
    reviews.append(folder, review_record("r1", "checks"))
    finding(folder, "f1", "item-a")
    assert len(lines(folder)) == 4
    assert reviews.check(folder).problems == []


def test_a_folder_in_another_repository_is_refused_even_with_a_valid_name(tmp_path):
    other = make_repo(tmp_path / "other")
    make_repo(tmp_path / "store")
    folder = tmp_path / "store" / "data"
    with pytest.raises(reviews.ReviewsError, match=r"is inside a git repository;.*not one of its root commits"):
        reviews.append(folder, setup_record(tmp_path, records_repo=other))
    assert not folder.exists()


def test_a_folder_in_a_work_tree_with_no_name_anywhere_is_refused(tmp_path):
    make_repo(tmp_path / "store")
    with pytest.raises(reviews.ReviewsError, match=r"is inside a git repository;.*set records_repo"):
        reviews.append(tmp_path / "store" / "data", setup_record(tmp_path))


def test_a_work_tree_with_no_commits_is_refused(tmp_path):
    make_repo(tmp_path / "store", commit=False)
    with pytest.raises(reviews.ReviewsError, match="no commits"):
        reviews.append(tmp_path / "store" / "data", setup_record(tmp_path, records_repo="a" * 40))


def test_a_record_naming_a_different_repository_than_the_file_does_is_refused(tmp_path):
    root = make_repo(tmp_path / "store")
    folder = tmp_path / "store" / "data"
    reviews.append(folder, setup_record(tmp_path, records_repo=root))
    reviews.append(folder, wave_record())
    other = make_repo(tmp_path / "other")
    with pytest.raises(reviews.ReviewsError, match="more than one records_repo"):
        reviews.append(folder, {**setup_record(tmp_path, records_repo=other), "id": "setup-2"})
    assert len(lines(folder)) == 2


def test_a_name_is_a_forty_character_lowercase_hex_id(tmp_path):
    for bad in ("a" * 39, "A" * 40, "g" * 40, 7):
        with pytest.raises(reviews.ReviewsError, match="records_repo"):
            reviews.append(tmp_path / "out", setup_record(tmp_path, records_repo=bad))


def test_a_seeds_folder_in_the_named_repository_works_through_a_seed_line(tmp_path):
    root = make_repo(tmp_path / "store")
    folder = tmp_path / "store" / "seeds"
    with pytest.raises(reviews.ReviewsError, match="is inside a git repository;"):
        reviews.append(folder, seed_record())
    reviews.append(folder, seed_record(records_repo=root))
    reviews.append(folder, {"kind": "cleared", "id": "c0", "seed": "s0", "reason": "taken out"})
    assert len(lines(folder, "seeds.jsonl")) == 2


def test_the_git_folder_is_always_refused(tmp_path):
    root = make_repo(tmp_path / "store")
    with pytest.raises(reviews.ReviewsError, match="is inside a git repository;"):
        reviews.append(tmp_path / "store" / ".git" / "records", setup_record(tmp_path, records_repo=root))


def test_a_folder_outside_every_work_tree_may_carry_a_name_and_never_two(tmp_path):
    reviews.append(tmp_path / "out", setup_record(tmp_path, records_repo="a" * 40))
    with pytest.raises(reviews.ReviewsError, match="differs"):
        reviews.append(tmp_path / "out", {**setup_record(tmp_path, records_repo="b" * 40), "id": "setup-2"})
