"""A pytest plugin that writes a test suite's results as review records.

Load it with ``-p ai_output_evals.pytest_reviews``; it has no entry point, so it never loads on its own.
Without ``--review-records`` it does nothing. Each failing call phase of a matched test becomes a
``finding``, and the session becomes one ``review`` whose ``scope`` holds every item a matched test
ran. The format and the config file are described in docs/reviews.md.
"""

from __future__ import annotations

import json
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from . import reviews

REQUIRED = ("wave", "layer", "variant", "subject", "round", "model", "settings", "rules")
OPTIONAL = ("commit", "base_commit", "tree", "arm", "rerun", "reconstructed", "prompt_sha256", "prompt_file", "inputs",
            "question_form", "presentation_order", "evidence_form", "evidence_condition", "sees_earlier")
RULE_KEYS = ("match", "category", "item", "item_param", "location", "location_param", "master", "master_param")
FIELDS = ("category", "item", "location", "master")


def pytest_addoption(parser):
    group = parser.getgroup("reviews", "review records")
    group.addoption("--review-records", metavar="DIR", help="write the results of matched tests as review records in this folder")
    group.addoption("--review-config", metavar="FILE", help="JSON file naming the review fields and which tests are which category")


def pytest_configure(config):
    config.addinivalue_line("markers", "review(category=, item=, location=, master=): fill the review fields the config leaves unset")
    if config.getoption("--review-records"):
        config.pluginmanager.register(Recorder(config), "ai_output_evals_review_recorder")


def load_config(path) -> dict:
    """Read the config file; refuse an unknown key, a missing field or a rule that names a field twice."""
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise pytest.UsageError(f"--review-config {path}: {e}") from e
    if not isinstance(cfg, dict):
        raise pytest.UsageError("--review-config must hold a JSON object")
    unknown = set(cfg) - set(REQUIRED) - set(OPTIONAL)
    if unknown:
        raise pytest.UsageError(f"--review-config has unknown keys: {sorted(unknown)}")
    missing = [k for k in REQUIRED if k not in cfg]
    if missing:
        raise pytest.UsageError(f"--review-config lacks {missing}")
    if not isinstance(cfg["rules"], list):
        raise pytest.UsageError("--review-config rules must be a list")
    for i, rule in enumerate(cfg["rules"]):
        if not isinstance(rule, dict) or not isinstance(rule.get("match"), str):
            raise pytest.UsageError(f"--review-config rule {i} needs a match pattern")
        unknown = set(rule) - set(RULE_KEYS)
        if unknown:
            raise pytest.UsageError(f"--review-config rule {i} has unknown keys: {sorted(unknown)}")
        if any(not isinstance(v, str) for v in rule.values()):
            raise pytest.UsageError(f"--review-config rule {i}: every value must be a string")
        for f in FIELDS[1:]:
            if f in rule and f + "_param" in rule:
                raise pytest.UsageError(f"--review-config rule {i} sets {f} and {f}_param; keep one")
    return cfg


def head_commit(root) -> str:
    """HEAD of the repository holding ``root``, when no tracked file has changes: it names exactly what ran."""
    why = "--review-config needs commit, or base_commit with tree, or a clean git work tree at the rootdir"
    env = reviews._git_env()
    try:
        status = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
                                capture_output=True, env=env)
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, env=env)
    except OSError as e:
        raise pytest.UsageError(f"{why} ({e})") from e
    if status.returncode != 0 or head.returncode != 0:
        raise pytest.UsageError(f"{why}: {str(root)} is not a git work tree with a commit")
    if status.stdout.strip():
        raise pytest.UsageError(f"{why}: tracked files have changes, so HEAD does not name what runs")
    return head.stdout.decode().strip()


class Recorder:
    def __init__(self, config):
        self.dir = Path(config.getoption("--review-records"))
        path = config.getoption("--review-config")
        if not path:
            raise pytest.UsageError("--review-records needs --review-config")
        if config.getoption("numprocesses", None) or config.getoption("dist", "no") != "no" or hasattr(config, "workerinput"):
            raise pytest.UsageError("the review plugin cannot run under pytest-xdist: each worker would write its own review")
        cfg = load_config(path)
        self.rules = cfg.pop("rules")
        if "commit" not in cfg and not ("base_commit" in cfg and "tree" in cfg):
            cfg["commit"] = head_commit(config.rootpath)
        self.base = cfg
        try:
            held = reviews.load_state(self.dir).records if (self.dir / reviews.RECORDS_FILE).exists() else []
            reviews._refuse_wrong_repo(self.dir, held)
        except reviews.ReviewsError as e:
            raise pytest.UsageError(f"--review-records: {e}") from e
        self.resolved: dict[str, dict] = {}
        self.scope: list[str] = []
        self.categories: set[str] = set()
        self.masters: set[str] = set()
        self.findings: list[dict] = []
        self.counts = {"skipped": 0, "xfail": 0, "setup errors": 0, "teardown errors": 0}
        self.lines: list[str] = []

    # --- collection: decide which tests are matched and refuse one that cannot name its item ---

    def _marks(self, test) -> dict:
        found = list(test.iter_markers("review"))
        from_params = getattr(getattr(test, "callspec", None), "marks", [])
        found.sort(key=lambda m: m not in from_params)  # a mark on one pytest.param is closer than one on the function
        out: dict = {}
        for m in found:
            bad = set(m.kwargs) - set(FIELDS)
            if m.args or bad:
                raise pytest.UsageError(f"{test.nodeid}: the review marker takes only {FIELDS} as keywords, not {sorted(bad) or 'positional arguments'}")
            for k, v in m.kwargs.items():
                out.setdefault(k, v)
        return out

    def _resolve(self, test) -> dict | None:
        rule = next((r for r in self.rules if fnmatchcase(test.nodeid, r["match"])), None)
        marks = self._marks(test)
        if rule is None and not marks:
            return None
        params = getattr(getattr(test, "callspec", None), "params", {})
        out = {}
        for f in FIELDS:
            r = rule or {}
            name = r.get(f + "_param")
            if name is not None:
                if name not in params:
                    raise pytest.UsageError(f"{test.nodeid}: the config names parameter {name!r} for {f}, which the test lacks")
                value = params[name]
            else:
                value = r.get(f)
            if value is None:
                value = marks.get(f)  # the config wins where both set a field
            out[f] = None if value is None else str(value)
        unset = [f for f in ("category", "item", "location") if out[f] is None]
        if unset:
            raise pytest.UsageError(f"{test.nodeid}: {', '.join(unset)} unset by the config, the marker and the parameters")
        return out

    @pytest.hookimpl(trylast=True)  # after -k and -m have dropped their tests
    def pytest_collection_modifyitems(self, session, config, items):
        for test in items:
            fields = self._resolve(test)
            if fields is not None:
                self.resolved[test.nodeid] = fields

    # --- results ---

    def pytest_runtest_logreport(self, report):
        fields = self.resolved.get(report.nodeid)
        if fields is None:
            return
        if hasattr(report, "wasxfail") or (report.when == "call" and str(report.longrepr).startswith("[XPASS(strict)]")):
            if report.when != "setup" or report.skipped:
                self.counts["xfail"] += 1
            return
        if report.when == "setup":
            if report.skipped:
                self.counts["skipped"] += 1
            elif report.failed:
                self.counts["setup errors"] += 1
        elif report.when == "teardown":
            if report.failed:
                self.counts["teardown errors"] += 1
        elif report.skipped:
            self.counts["skipped"] += 1
        else:
            self.scope.append(fields["item"])
            self.categories.add(fields["category"])
            if fields["master"] is not None:
                self.masters.add(fields["master"])
            if report.failed:
                crash = getattr(report.longrepr, "reprcrash", None)
                finding = {"kind": "finding", "item": fields["item"], "category": fields["category"], "location": fields["location"],
                           "confidence": None, "confidence_kind": "none", "source": report.nodeid}
                if fields["master"] is not None:
                    finding["master"] = fields["master"]
                if crash is not None and crash.message:
                    finding["claim"] = crash.message[:300]
                self.findings.append(finding)

    def pytest_sessionfinish(self, session):
        if not self.scope:
            self.lines.append("no matched test ran, so no review was written")
            return
        review = {**self.base, "kind": "review", "scope": list(dict.fromkeys(self.scope)), "covers": sorted(self.categories)}
        if self.masters:
            review["masters"] = sorted(self.masters)
        try:
            written = reviews.append(self.dir, review)
            for finding in self.findings:
                reviews.append(self.dir, {**finding, "review": written["id"]})
        except reviews.ReviewsError as e:
            self.lines.append(f"cannot write the records: {e}")
            session.exitstatus = pytest.ExitCode.INTERNAL_ERROR
            return
        self.lines.append(f"wrote review {written['id']} over {len(review['scope'])} items and {len(self.findings)} findings to {self.dir}")

    def pytest_terminal_summary(self, terminalreporter):
        shown = ", ".join(f"{n} {k}" for k, n in self.counts.items() if n)
        terminalreporter.section("review records")
        for line in self.lines:
            terminalreporter.write_line(line)
        if shown:
            terminalreporter.write_line(f"not written as findings: {shown}")
