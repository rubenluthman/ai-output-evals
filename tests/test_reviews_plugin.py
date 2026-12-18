"""The pytest plugin: results of matched tests as review records.

Each test builds a throwaway project with pytester and runs pytest on it with the plugin loaded by name.
Every item, layer and category is made up.
"""

import json
import os
import shutil
import subprocess
import tomllib
from importlib.util import find_spec
from pathlib import Path

import pytest

from ai_output_evals import reviews
from test_reviews_support import setup_record, wave_record

pytest_plugins = ["pytester"]
PLUGIN = ["-p", "ai_output_evals.pytest_reviews"]

CHECKS = '''
import pytest

CASES = [("item-a", "x", "M1"), ("item-b", "y", "M2"), ("item-c", "z", "M1")]

@pytest.mark.parametrize("name,place,master", CASES)
def test_check(name, place, master):
    assert name != "item-b"
'''
RULE = {"match": "test_checks.py::test_check*", "category": "cat-1", "item_param": "name", "location_param": "place", "master_param": "master"}


@pytest.fixture(autouse=True)
def no_git_environment(monkeypatch):
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key)


def project(pytester, tmp_path, source=CHECKS, rules=(RULE,), config=None, name="test_checks.py", drop=(), folder=None, setup_extra=None):
    """Make the records folder (setup and wave only), the config file and the test file; return the pytest arguments."""
    folder = folder or tmp_path / "data"
    reviews.append(folder, setup_record(tmp_path, **(setup_extra or {})))
    reviews.append(folder, wave_record())
    cfg = {"wave": "w1", "layer": "checks", "variant": "v-checks", "subject": "subj", "round": 1, "model": "model-1",
           "settings": {}, "commit": "c1", "rules": list(rules), **(config or {})}
    for key in drop:
        del cfg[key]
    path = tmp_path / "review.json"
    path.write_text(json.dumps(cfg))
    pytester.makeini("[pytest]\n")  # makes the project folder the rootdir, so node ids start at the test file
    pytester.makepyfile(**{name.removesuffix(".py"): source})
    return folder, [*PLUGIN, f"--review-records={folder}", f"--review-config={path}"]


def written(folder):
    st = reviews.load_state(folder)
    return st.live("review"), st.live("finding")


def test_a_failing_parametrized_test_writes_one_finding_per_failing_parameter_set(pytester, tmp_path):
    folder, args = project(pytester, tmp_path)
    result = pytester.runpytest(*args)
    result.assert_outcomes(passed=2, failed=1)
    revs, found = written(folder)
    assert len(revs) == 1
    assert revs[0]["scope"] == ["item-a", "item-b", "item-c"]  # what the layer looked at, passed or failed
    assert revs[0]["covers"] == ["cat-1"]
    assert revs[0]["layer"] == "checks" and revs[0]["commit"] == "c1"
    assert len(found) == 1
    f = found[0]
    assert (f["item"], f["category"], f["location"], f["master"]) == ("item-b", "cat-1", "y", "M2")
    assert f["key"] == "item-b|cat-1|y"
    assert f["review"] == revs[0]["id"]
    assert f["confidence"] is None and f["confidence_kind"] == "none"
    assert f["source"].endswith("test_check[item-b-y-M2]")
    result.stdout.fnmatch_lines(["*wrote review * over 3 items and 1 findings*"])


def test_a_session_with_no_failure_writes_the_review_and_no_finding(pytester, tmp_path):
    rule = {"match": "test_checks.py::test_check", "category": "cat-1", "item": "item-a", "location": "x"}
    folder, args = project(pytester, tmp_path, source="def test_check():\n    pass\n", rules=[rule])
    pytester.runpytest(*args)
    revs, found = written(folder)
    assert revs[0]["scope"] == ["item-a"]
    assert found == []


def test_the_plugin_loaded_without_the_options_does_nothing(pytester, tmp_path):
    pytester.makepyfile(test_checks=CHECKS)
    result = pytester.runpytest(*PLUGIN)
    result.assert_outcomes(passed=2, failed=1)
    assert "review records" not in result.stdout.str()
    assert not (tmp_path / "data").exists()


def test_no_entry_point_loads_the_plugin_into_every_run():
    pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    assert "pytest11" not in pyproject.get("project", {}).get("entry-points", {})


def test_the_marker_on_one_param_sets_its_category_and_the_config_wins_where_both_set_one(pytester, tmp_path):
    source = '''
import pytest

@pytest.mark.review(category="cat-1")
@pytest.mark.parametrize("name,place", [
    ("item-a", "x"),
    pytest.param("item-b", "y", marks=pytest.mark.review(category="cat-2")),
])
def test_marked(name, place):
    assert False

@pytest.mark.review(category="cat-2")
@pytest.mark.parametrize("name,place", [("item-c", "z")])
def test_fixed(name, place):
    assert False

@pytest.mark.review(category="cat-2", item="item-d", location="w")
def test_only_marked():
    assert False
'''
    rules = [{"match": "test_checks.py::test_marked*", "item_param": "name", "location_param": "place"},
             {"match": "test_checks.py::test_fixed*", "category": "cat-1", "item_param": "name", "location_param": "place"}]
    folder, args = project(pytester, tmp_path, source=source, rules=rules)
    pytester.runpytest(*args)
    revs, found = written(folder)
    got = {f["item"]: f["category"] for f in found}
    assert got == {"item-a": "cat-1", "item-b": "cat-2", "item-c": "cat-1", "item-d": "cat-2"}
    assert revs[0]["covers"] == ["cat-1", "cat-2"]
    assert next(f for f in found if f["item"] == "item-d")["location"] == "w"


@pytest.mark.parametrize("rule, source, field", [
    ({"match": "test_checks.py::test_check*", "category": "cat-1", "location_param": "place"}, CHECKS, "item"),
    ({"match": "test_checks.py::test_check*", "category": "cat-1", "item_param": "name"}, CHECKS, "location"),
    ({"match": "test_checks.py::test_check*", "item_param": "name", "location_param": "place"}, CHECKS, "category"),
])
def test_a_matched_test_whose_field_is_unset_stops_the_run_naming_the_test(pytester, tmp_path, rule, source, field):
    folder, args = project(pytester, tmp_path, rules=[rule])
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*test_checks.py::test_check*: {field} unset*"])
    assert reviews.load_state(folder).live("review") == []  # nothing written, no test ran


def test_a_config_parameter_the_test_lacks_stops_the_run(pytester, tmp_path):
    folder, args = project(pytester, tmp_path, rules=[{**RULE, "item_param": "nope"}])
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*parameter 'nope'*"])


def test_xfail_skip_and_setup_errors_are_counted_and_are_not_findings(pytester, tmp_path):
    source = '''
import pytest

@pytest.fixture
def broken():
    raise RuntimeError("harness")

@pytest.fixture
def messy():
    yield
    raise RuntimeError("cleanup")

@pytest.mark.xfail(reason="known")
def test_known():
    assert False

@pytest.mark.xfail(reason="known", strict=True)
def test_fixed_now():
    pass

@pytest.mark.skip(reason="not now")
def test_skipped():
    assert False

def test_setup_error(broken):
    pass

def test_teardown_error(messy):
    pass

def test_real():
    assert False
'''
    names = ["known", "fixed_now", "skipped", "setup_error", "teardown_error", "real"]
    rules = [{"match": f"test_checks.py::test_{n}", "category": "cat-1", "item": f"item-{n}", "location": "x"} for n in names]
    folder, args = project(pytester, tmp_path, source=source, rules=rules)
    result = pytester.runpytest(*args)
    revs, found = written(folder)
    assert [f["item"] for f in found] == ["item-real"]
    assert revs[0]["scope"] == ["item-teardown_error", "item-real"]  # a setup error, a skip and a known failure were not looked at
    result.stdout.fnmatch_lines(["*not written as findings: 1 skipped, 2 xfail, 1 setup errors, 1 teardown errors*"])


def test_a_run_under_xdist_is_refused(pytester, tmp_path):
    folder, args = project(pytester, tmp_path)
    extra = ["-n", "2"]
    if not find_spec("xdist"):  # a stand-in for the option xdist adds, so the check runs without it
        pytester.makeconftest("def pytest_addoption(parser):\n    parser.addoption('--numprocesses', default=None)\n")
        extra = ["--numprocesses=2"]
    result = pytester.runpytest(*args, *extra)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*xdist*"])
    assert reviews.load_state(folder).live("review") == []


@pytest.mark.parametrize("edit, message", [
    ({"surprise": 1}, "unknown keys"),
    ({"rules": [{"match": "x", "surprise": "y"}]}, "unknown keys"),
    ({"rules": [{"match": "x", "item": "a", "item_param": "b"}]}, "keep one"),
])
def test_the_config_refuses_a_key_it_does_not_know(pytester, tmp_path, edit, message):
    folder, args = project(pytester, tmp_path, config=edit)
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*{message}*"])


def test_the_config_needs_a_commit_or_a_tree_outside_a_git_work_tree(pytester, tmp_path):
    folder, args = project(pytester, tmp_path, drop=["commit"])
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*commit*"])


def make_repo(path):
    def git(*a):
        return subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=nobody", "add", "-A")
    git("-c", "user.name=t", "-c", "user.email=nobody", "commit", "-q", "-m", "first")
    return git


def test_a_missing_commit_is_head_when_tracked_files_have_no_changes(pytester, tmp_path):
    folder, args = project(pytester, tmp_path, drop=["commit"])
    git = make_repo(pytester.path)
    pytester.runpytest(*args)
    assert written(folder)[0][0]["commit"] == git("rev-parse", "HEAD")


def test_a_missing_commit_is_refused_while_a_tracked_file_has_changes(pytester, tmp_path):
    folder, args = project(pytester, tmp_path, drop=["commit"])
    make_repo(pytester.path)
    (pytester.path / "test_checks.py").write_text(CHECKS + "\n# edited\n")
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*tracked files have changes*"])


def test_a_commit_in_the_config_is_kept_and_head_is_not_read(pytester, tmp_path):
    folder, args = project(pytester, tmp_path)
    make_repo(pytester.path)
    pytester.runpytest(*args)
    assert written(folder)[0][0]["commit"] == "c1"


def test_the_review_lists_the_masters_of_the_items_in_scope(pytester, tmp_path):
    folder, args = project(pytester, tmp_path)
    pytester.runpytest(*args)
    assert written(folder)[0][0]["masters"] == ["M1", "M2"]


def test_a_skipped_test_adds_no_master_and_no_named_master_leaves_the_field_out(pytester, tmp_path):
    source = """
import pytest

@pytest.mark.skip
def test_a():
    pass

def test_b():
    pass
"""
    rules = [{"match": "test_checks.py::test_a", "category": "cat-1", "item": "item-a", "location": "x", "master": "M9"},
             {"match": "test_checks.py::test_b", "category": "cat-1", "item": "item-b", "location": "x"}]
    folder, args = project(pytester, tmp_path, source=source, rules=rules)
    pytester.runpytest(*args)
    assert "masters" not in written(folder)[0][0]


def test_the_marker_refuses_a_key_it_does_not_know(pytester, tmp_path):
    source = """
import pytest

@pytest.mark.review(catgory="cat-1")
def test_check():
    pass
"""
    folder, args = project(pytester, tmp_path, source=source, rules=[])
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*review marker takes only*"])


def test_a_write_the_records_refuse_fails_the_run(pytester, tmp_path):
    folder, args = project(pytester, tmp_path, source="def test_check():\n    assert False\n",
                           rules=[{"match": "test_checks.py::test_check", "category": "cat-1", "item": "a|b", "location": "x"}])
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.INTERNAL_ERROR
    result.stdout.fnmatch_lines(["*cannot write the records*"])


def make_store(path):
    """A throwaway repository with one commit; returns its root commit."""
    path.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    def git(*a):
        return subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=nobody", "-c", "core.hooksPath=", "-c", "commit.gpgsign=false", *a],
                              check=True, capture_output=True, text=True, env=env).stdout.strip()
    git("init", "-q")
    (path / "keep.txt").write_text(str(path))  # unlike content, so two repositories never share a root commit
    git("add", "-A")
    git("commit", "-q", "-m", "first")
    return git("rev-list", "--max-parents=0", "HEAD")


def test_the_plugin_accepts_a_records_folder_in_the_repository_its_setup_names(pytester, tmp_path):
    store = tmp_path / "store"
    root = make_store(store)
    folder, args = project(pytester, tmp_path, folder=store / "data", setup_extra={"records_repo": root})
    result = pytester.runpytest(*args)
    assert result.ret != pytest.ExitCode.USAGE_ERROR
    assert len(written(folder)[1]) == 1


def test_the_plugin_refuses_a_records_folder_in_the_repository_under_test(pytester, tmp_path):
    root = make_store(tmp_path / "store")
    under_test = make_store(pytester.path / "sub")
    outside, args = project(pytester, tmp_path, setup_extra={"records_repo": root})
    folder = pytester.path / "sub" / "data"
    shutil.copytree(outside, folder)  # the records were written outside; the plugin is pointed at a copy inside the repository under test
    args = [a.replace(str(outside), str(folder)) for a in args]
    assert under_test != root
    result = pytester.runpytest(*args)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*is inside a git repository;*root commit*"])
