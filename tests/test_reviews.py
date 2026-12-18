"""Tests for the record format, the writer and ``reviews check``. Expected values are worked out by hand
from the fixture in test_reviews_support.py."""

import json
import os
import subprocess
import sys
import textwrap
import time

import pytest
from test_reviews_support import SHA0, build, finding, judgment, lines, review_record, round_one, setup_record, sha, wave_record

from ai_output_evals import reviews
from ai_output_evals.cli import main


def problems(folder, **kw):
    return reviews.check(folder, **kw).problems


def test_a_whole_folder_checks_clean(tmp_path):
    folder = round_one(tmp_path)
    assert problems(folder) == []
    assert reviews.check(folder).records == 1 + 1 + 3 + 6 + 7


def test_unknown_layer_and_category_are_refused(tmp_path):
    folder = round_one(tmp_path)
    with pytest.raises(reviews.ReviewsError, match="layer 'nope'"):
        reviews.append(folder, {**wave_record("w9"), "variants": [{**wave_record()["variants"][0], "layer": "nope"}]})
    with pytest.raises(reviews.ReviewsError, match="category 'cat-9'"):
        finding(folder, "fx", "item-a", "cat-9")
    with pytest.raises(reviews.ReviewsError, match="comes before any setup"):
        reviews.append(tmp_path / "empty", wave_record())


def test_a_line_without_the_schema_or_with_another_is_refused(tmp_path):
    folder = round_one(tmp_path)
    with pytest.raises(reviews.ReviewsError, match="schema"):
        reviews.append(folder, {**review_record("rx", "checks"), "schema": "other-1"})
    path = folder / "records.jsonl"
    rec = json.loads(lines(folder)[-1])
    del rec["schema"]
    path.write_text(path.read_text() + json.dumps(rec) + "\n")
    assert any("schema" in p for p in problems(folder))
    with pytest.raises(reviews.ReviewsError, match="schema"):
        reviews.append(folder, review_record("ry", "checks"))


def test_the_writer_refuses_a_git_work_tree_even_one_not_made_yet(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for folder in (repo, repo / "not" / "made" / "yet", repo / ".git" / "records"):
        with pytest.raises(reviews.ReviewsError, match="is inside a git repository;"):
            reviews.append(folder, setup_record(tmp_path))
    assert not (repo / "not").exists()  # the folder is made only after the check


def run_writers(folder, ids_per_process):
    code = textwrap.dedent("""
        import sys, time
        from pathlib import Path
        from ai_output_evals import reviews
        folder, start, ids = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
        while not start.exists():
            time.sleep(0.001)
        for fid in ids:
            try:
                reviews.append(folder, {"kind": "finding", "id": fid, "review": "r1", "item": "item-a", "category": "cat-1",
                                        "location": "x", "confidence": None, "confidence_kind": "none"})
            except reviews.ReviewsError as e:
                assert "duplicate id" in str(e), e
    """)
    start = folder.parent / "go"
    procs = [subprocess.Popen([sys.executable, "-c", code, str(folder), str(start), *ids]) for ids in ids_per_process]
    start.write_text("go")
    deadline = time.monotonic() + 120
    for p in procs:
        assert p.wait(timeout=max(1, deadline - time.monotonic())) == 0


def test_two_processes_appending_200_lines_each_leave_400_whole_lines(tmp_path):
    folder = build(tmp_path)
    before = len(lines(folder))
    run_writers(folder, [[f"a{i}" for i in range(200)], [f"b{i}" for i in range(200)]])
    out = lines(folder)
    assert len(out) == before + 400
    assert len({json.loads(x)["id"] for x in out}) == before + 400
    assert problems(folder) == []


def test_the_lock_makes_two_writers_of_the_same_ids_write_each_once(tmp_path):
    folder = build(tmp_path)
    ids = [f"c{i}" for i in range(200)]
    run_writers(folder, [ids, ids])
    assert len(lines(folder)) == 5 + 200


def test_a_duplicate_id_is_refused_and_reported(tmp_path):
    folder = round_one(tmp_path)
    with pytest.raises(reviews.ReviewsError, match="duplicate id 'f1'"):
        finding(folder, "f1", "item-z")
    path = folder / "records.jsonl"
    path.write_text(path.read_text() + lines(folder)[-1] + "\n")
    assert any("duplicate id" in p for p in problems(folder))


def write_raw(folder, records):
    with (folder / "records.jsonl").open("a") as f:
        for r in records:
            f.write(json.dumps({"schema": reviews.SCHEMA, "at": "2026-01-01T00:00:00Z", **r}) + "\n")


def test_loops_and_double_supersedes_are_reported(tmp_path):
    folder = round_one(tmp_path)
    base = {"kind": "finding", "review": "r1", "item": "item-a", "category": "cat-1", "location": "y", "confidence": None, "confidence_kind": "none"}
    write_raw(folder, [
        {**base, "id": "s1", "supersedes": "s2", "reason": "r"},  # s1 and s2 supersede each other
        {**base, "id": "s2", "supersedes": "s1", "reason": "r"},
        {**base, "id": "t1", "supersedes": "f2", "reason": "r"},  # two records supersede f2
        {**base, "id": "t2", "supersedes": "f2", "reason": "r"},
        {"kind": "defect", "id": "x1", "subject": "subj", "item": "item-a", "location": "y", "category": "cat-1", "found_by": "audit",
         "supersedes": "f3", "reason": "r"},  # across kinds
        {"kind": "judgment", "id": "m1", "review": "r2", "finding": "f2", "call": "merge", "into": "f3", "reason": "r"},  # f2 -> f3 -> f2
        {"kind": "judgment", "id": "m2", "review": "r2", "finding": "f3", "call": "merge", "into": "f2", "reason": "r"},
    ])
    found = "\n".join(problems(folder))
    assert "s1: supersedes loop" in found and "s2: supersedes loop" in found
    assert "t1: also supersedes f2" in found and "t2: also supersedes f2" in found
    assert "x1: supersedes f3, a finding, not a defect" in found
    assert found.count("merge loop") >= 2


def test_the_writer_refuses_a_second_superseder_and_a_merge_loop(tmp_path):
    folder = round_one(tmp_path)
    base = {"kind": "finding", "review": "r1", "item": "item-a", "category": "cat-1", "location": "y", "confidence": None, "confidence_kind": "none"}
    reviews.append(folder, {**base, "id": "t1", "supersedes": "f2", "reason": "r"})
    with pytest.raises(reviews.ReviewsError, match="only one record may"):
        reviews.append(folder, {**base, "id": "t2", "supersedes": "f2", "reason": "r"})
    with pytest.raises(reviews.ReviewsError, match="merge loop"):
        judgment(folder, "m1", "r3", "f1", "merge", into="f6")  # f6 already merges into f1


def test_a_pipe_in_the_fields_the_key_joins_is_refused(tmp_path):
    folder = build(tmp_path)
    with pytest.raises(reviews.ReviewsError, match="holds '|'"):
        finding(folder, "fp", "item-a|b")
    with pytest.raises(reviews.ReviewsError, match="holds '|'"):
        finding(folder, "fp", "item-a", location="a|b")
    with pytest.raises(reviews.ReviewsError, match="holds '|'"):
        reviews.append(folder, {"kind": "defect", "subject": "subj", "item": "item-a", "location": "x|y", "category": "cat-1", "found_by": "audit"})
    assert finding(folder, "ok", "item-a")["key"] == "item-a|cat-1|x"


def test_item_aliases_are_refused_in_findings_and_scopes(tmp_path):
    names = tmp_path / "aliases.json"
    names.write_text(json.dumps({"item-old": "item-a"}))
    folder = build(tmp_path, "aliased", item_aliases={"file": "aliases.json", "sha256": sha(names.read_text())})
    with pytest.raises(reviews.ReviewsError, match="alias; write 'item-a'"):
        finding(folder, "fa", "item-old")
    with pytest.raises(reviews.ReviewsError, match="alias"):
        reviews.append(folder, review_record("rz", "checks", scope=["item-old"]))
    names.write_text("{}")
    assert any("no longer matches" in p for p in problems(folder))


def test_a_review_that_differs_from_its_wave_variant_is_refused(tmp_path):
    folder = build(tmp_path)
    variant = wave_record("w2", "p")
    variant["variants"][0].update(question_form="absolute", prompt_sha256=SHA0)
    reviews.append(folder, variant)
    ok = review_record("rw", "checks", wave="w2", prefix="p", question_form="absolute", prompt_sha256=SHA0)
    reviews.append(folder, ok)
    for change, match in (({"question_form": "pairwise"}, "question_form"), ({"evidence_form": "crop"}, "evidence_form"),
                          ({"sees_earlier": True}, "sees_earlier"), ({"model": "model-2"}, "model"),
                          ({"prompt_sha256": sha("other")}, "prompt_sha256"), ({"settings": {"t": 1}}, "settings")):
        with pytest.raises(reviews.ReviewsError, match=f"{match} differs"):
            reviews.append(folder, {**ok, "id": "rv", **change})


def test_a_later_setup_may_add_but_not_remove_or_rename(tmp_path):
    folder = round_one(tmp_path)
    grown = setup_record(tmp_path)
    grown["id"] = "setup-2"
    grown["categories"] = grown["categories"] + [{"name": "cat-4", "definition": "d", "threshold": "t", "judgeable": True}]
    reviews.append(folder, grown)
    finding(folder, "fnew", "item-a", "cat-4")
    for broken in ({**grown, "id": "s3", "categories": grown["categories"][1:]},
                   {**grown, "id": "s4", "layers": grown["layers"][:2]},
                   {**grown, "id": "s5", "dataset": "final"}):
        with pytest.raises(reviews.ReviewsError, match="cannot"):
            reviews.append(folder, broken)


def test_first_seen_wave_comes_from_the_key_not_the_findings_own_wave(tmp_path):
    folder = round_one(tmp_path)
    reviews.append(folder, wave_record("w2", "p"))
    reviews.append(folder, review_record("r4", "checks", wave="w2", prefix="p", rnd=2))
    finding(folder, "g1", "item-a", "cat-1", review="r4")  # same key as f1, written in w2
    finding(folder, "g2", "item-a", "cat-2", review="r4")  # a key no earlier wave holds
    first = reviews.first_seen_waves(reviews.load_state(folder))
    assert first["g1"] == "w1" and first["g2"] == "w2" and first["f1"] == "w1"
    assert main(["reviews", "check", str(folder), "--first-seen"]) == 0


def test_a_changed_analysis_plan_is_listed_and_fails_only_for_final_data(tmp_path):
    plan = tmp_path / "plan.txt"
    plan.write_text("question one")
    for dataset, exit_code in (("pilot", 0), ("final", 1)):
        folder = tmp_path / dataset
        reviews.append(folder, setup_record(tmp_path, dataset))
        reviews.append(folder, wave_record("w1", analysis_plan={"file": "plan.txt", "sha256": sha("question one")}))
        assert main(["reviews", "check", str(folder)]) == 0
        plan.write_text("question two")
        assert main(["reviews", "check", str(folder)]) == exit_code
        assert any("analysis_plan" in x for x in (reviews.check(folder).notes + reviews.check(folder).problems))
        plan.write_text("question one")


def test_a_scope_file_whose_hash_changed_is_reported(tmp_path):
    folder = build(tmp_path)
    scope = tmp_path / "scope.txt"
    scope.write_text("item-a\nitem-b\n")
    reviews.append(folder, review_record("rs", "checks", scope=None) | {"scope": None, "scope_file": "scope.txt", "scope_sha256": sha("item-a\nitem-b\n")})
    assert problems(folder) == []
    scope.write_text("item-a\n")
    assert any("scope_file scope.txt no longer matches" in p for p in problems(folder))


def test_a_defect_on_an_uncommitted_state_needs_seen_by(tmp_path):
    folder = build(tmp_path)
    reviews.append(folder, {**review_record("rt", "checks"), "commit": None, "base_commit": "c1", "tree": "t1"})
    d = {"kind": "defect", "id": "d1", "subject": "subj", "item": "item-a", "location": "x", "category": "cat-1", "found_by": "audit"}
    reviews.append(folder, d)
    assert any("d1: needs seen_by" in p for p in problems(folder))
    reviews.append(folder, {**d, "id": "d2", "seen_by": ["rt"]})
    reviews.append(folder, {**d, "id": "d3", "fixed_in": "t1"})
    assert [p for p in problems(folder) if "needs seen_by" in p] == ["d1: needs seen_by; review rt looked at an uncommitted state"]


def git(repo, *args):
    # A commit hook sets GIT_INDEX_FILE and friends; the throwaway repository must not inherit them.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


def test_check_with_a_repo_lists_a_build_commit_with_no_review_and_not_a_docs_commit(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for k, v in (("core.hooksPath", "/dev/null"), ("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        git(repo, "config", k, v)

    def commit(path, text):
        (repo / path).parent.mkdir(exist_ok=True)
        (repo / path).write_text(text)
        git(repo, "add", path)
        git(repo, "commit", "-q", "-m", f"change {path}")
        return git(repo, "rev-parse", "HEAD")

    start = commit("README.md", "x")
    reviewed = commit("build/a.py", "1")
    commit("docs/guide.md", "2")
    unreviewed = commit("build/b.py", "3")
    folder = build(tmp_path)
    reviews.append(folder, {**review_record("rc", "checks"), "commit": reviewed})
    found = problems(folder, repo=repo, branch="main", since=start, paths=["build/*.py", "src/*.py"])
    assert found == [f"commit {unreviewed[:10]} has no review line: change build/b.py"]
    assert main(["reviews", "check", str(folder), "--repo", str(repo), "--branch", "main", "--since", start, "--paths", "build/*.py"]) == 1
    with pytest.raises(reviews.ReviewsError, match="--paths"):
        reviews.check(folder, repo=repo)


def test_exit_codes(tmp_path, capsys):
    assert main(["reviews", "check", str(tmp_path / "nothing")]) == 2
    folder = round_one(tmp_path)
    assert main(["reviews", "check", str(folder)]) == 0
    with (folder / "records.jsonl").open("a") as f:
        f.write("not json\n")
    assert main(["reviews", "check", str(folder)]) == 1
    assert "not JSON" in capsys.readouterr().out
