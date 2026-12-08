"""Case folders, running a program on one, and provenance.

A case folder holds ``case.json`` plus the files it names. A program is any command that takes
``{case}`` and ``{out}`` and writes ``{out}/output.json``. See the README for both formats.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shlex
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from . import __version__
from .scorers import SCORERS, Case, Output
from .text import STOPWORDS, words


@dataclass
class CaseFolder:
    path: Path
    data: dict[str, Any]
    case: Case
    input_sha256: dict[str, str]

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def held_out(self) -> bool:
        return self.data.get("held_out") is True

    @property
    def input_chars(self) -> int:
        return sum(len(self._read(f)) for f in self.data.get("sources") or [])

    def _read(self, name: str) -> str:
        return (self.path / name).read_text(encoding="utf-8")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_case(path: str | Path) -> CaseFolder:
    path = Path(path)
    data = json.loads((path / "case.json").read_text(encoding="utf-8"))
    if "id" not in data:
        raise ValueError(f"{path}/case.json has no id")
    if not isinstance(data["id"], str) or not data["id"]:
        raise ValueError(f"{path}/case.json: id must be a non-empty string")
    language = data.get("language") or "en"
    if language not in STOPWORDS:
        raise ValueError(
            f"{path}/case.json: unsupported language {language!r}; supported: {', '.join(sorted(STOPWORDS))}"
        )
    held_out = data.get("held_out")
    if held_out is not None and not isinstance(held_out, bool):
        raise ValueError(f"{path}/case.json: held_out must be true or false")
    sources = data.get("sources") or []
    hashed = ["case.json", *sources]
    if data.get("reference"):
        hashed.append(data["reference"])
    fixed = data.get("fixed_lines")
    if fixed is None:
        fixed = []
    if not isinstance(fixed, list) or not all(isinstance(x, str) for x in fixed):
        raise ValueError(f"{path}/case.json: fixed_lines must be a list of strings")
    reference_transcript = None
    if data.get("reference_transcript") is not None:
        name = data["reference_transcript"]
        if not isinstance(name, str) or not name:
            raise ValueError(f"{path}/case.json: reference_transcript must be a file name")
        if importlib.util.find_spec("jiwer") is None:
            raise ValueError(
                f"{path}/case.json: reference_transcript needs jiwer: pip install 'ai-output-evals[speech]'"
            )
        hashed.append(name)
        reference_transcript = (path / name).read_text(encoding="utf-8")
    recordings = data.get("recordings")
    if recordings is None:
        recordings = []
    if not isinstance(recordings, list) or not all(isinstance(x, str) for x in recordings):
        raise ValueError(f"{path}/case.json: recordings must be a list of file names")
    hashed.extend(recordings)
    terms = data.get("terms")
    if terms is None:
        terms = []
    if not isinstance(terms, list):
        raise ValueError(f"{path}/case.json: terms must be a list of strings")
    try:
        case = Case(
            language=language,
            sources_text="\n".join((path / s).read_text(encoding="utf-8") for s in sources),
            slide_count=data.get("slide_count"),
            terms=terms,
            questions=list(data.get("questions") or []),
            expected_structure=data.get("expected_structure"),
            fixed_lines=fixed,
            reference_transcript=reference_transcript,
        )
    except ValueError as e:
        raise ValueError(f"{path}/case.json: {e}") from None
    key_file = path / "answer_key.json"
    if key_file.exists():
        case.answer_key = _load_answer_key(key_file, case.questions)
        case.answer_key_sha256 = sha256_file(key_file)
    return CaseFolder(path, data, case, {n: sha256_file(path / n) for n in hashed})


def _load_answer_key(file: Path, questions: list[dict[str, Any]]) -> dict[str, list[str]]:
    """The accepted answers per question id. Not part of ``input_sha256`` (ADR-0006)."""
    try:
        key = json.loads(file.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"{file}: not valid JSON: {e}") from None
    if not isinstance(key, dict):
        raise ValueError(f"{file}: must be a JSON object of question id to a list of accepted answers")
    answerable = {q.get("id"): bool(q.get("answerable")) for q in questions}
    for qid, accepted in key.items():
        if qid not in answerable:
            raise ValueError(f"{file}: {qid!r} is not a question in case.json")
        if not answerable[qid]:
            raise ValueError(f"{file}: {qid!r} is not answerable, so it cannot have an accepted answer")
        if (
            not isinstance(accepted, list)
            or not accepted
            or not all(isinstance(a, str) and words(a) for a in accepted)
        ):
            raise ValueError(f"{file}: {qid!r} must be a non-empty list of texts with at least one word each")
    return key


def case_paths(root: str | Path) -> list[Path]:
    """A folder is a case if it holds case.json; the root itself may be one."""
    root = Path(root)
    return [root] if (root / "case.json").exists() else sorted(p.parent for p in root.rglob("case.json"))


def duplicate_ids(folders: list[CaseFolder]) -> dict[str, list[Path]]:
    """Each case id that more than one folder holds, with those folders."""
    by_id: dict[str, list[Path]] = {}
    for f in folders:
        by_id.setdefault(f.id, []).append(f.path)
    return {i: paths for i, paths in by_id.items() if len(paths) > 1}


def describe_duplicate(case_id: str, paths: list[Path]) -> str:
    return f"case id {case_id!r} is used by {len(paths)} folders: {', '.join(str(p) for p in paths)}"


def find_cases(root: str | Path) -> list[CaseFolder]:
    """Every case under ``root``, in both sets. Raises ValueError when two folders share an id."""
    folders = [load_case(p) for p in case_paths(root)]
    if dups := duplicate_ids(folders):
        raise ValueError("; ".join(describe_duplicate(i, paths) for i, paths in dups.items()))
    return folders


def set_name(held_out: bool) -> str:
    return "held-out" if held_out else "everyday"


def select_cases(root: str | Path, held_out: bool = False) -> tuple[list[CaseFolder], list[str]]:
    """The cases of one set under ``root``, and the ids left out because they are in the other set.

    Raises ValueError when the chosen set is empty (ADR-0005).
    """
    folders = find_cases(root)
    if not folders:
        raise ValueError(f"no case.json found under {root}")
    chosen = [f for f in folders if f.held_out == held_out]
    if not chosen:
        if held_out:
            raise ValueError(f"no held-out cases under {root}")
        which = "the only case is" if len(folders) == 1 else f"all {len(folders)} are"
        raise ValueError(f"no everyday cases under {root}: {which} held out; pass --held-out")
    return chosen, sorted(f.id for f in folders if f.held_out != held_out)


def build_argv(template: str, case_dir: Path, out_dir: Path) -> list[str]:
    argv = [a.replace("{case}", str(case_dir)).replace("{out}", str(out_dir)) for a in shlex.split(template)]
    if not argv:
        raise ValueError("empty command")
    return argv


@dataclass
class Collected:
    output: Output
    meta: dict[str, Any]
    error: str | None = None


def collect_output(out_dir: Path) -> Collected:
    f = out_dir / "output.json"
    if not f.exists():
        return Collected(Output(), {}, "program wrote no output.json")
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
        out = Output(
            note=str(raw.get("note") or ""),
            answers=list(raw.get("answers") or []),
            transcript=str(raw.get("transcript") or ""),
        )
        return Collected(out, dict(raw.get("meta") or {}))
    except (ValueError, TypeError, AttributeError) as e:
        return Collected(Output(), {}, f"output.json is not valid: {e}")


PROGRAM_META_KEYS = ("git_commit", "model", "prompt_hash", "seed", "temperature", "input_tokens", "output_tokens")


def provenance(
    folder: CaseFolder, meta: Mapping[str, Any], command: str, provider: str, extra: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Everything needed to say exactly what produced a score."""
    return {
        "ai_output_evals_version": __version__,
        "command": command,
        "provider": provider,
        "program": {k: meta.get(k) for k in PROGRAM_META_KEYS},
        "input_sha256": folder.input_sha256,
        "scorer_versions": {n: s.version for n, s in SCORERS.items()},
        **(extra or {}),
    }


@dataclass
class RunResult:
    collected: Collected
    exit_code: int
    stderr_tail: str
    seconds: float
    out_dir: Path = field(default_factory=Path)


def run_case_sync(template: str, folder: CaseFolder, env: Mapping[str, str], timeout: float = 300) -> RunResult:
    """Run the program once, without Inspect. Used by tests and by ``ai-output-evals score-run``."""
    with tempfile.TemporaryDirectory(prefix="ai-output-evals-") as d:
        out = Path(d)
        t0 = time.monotonic()
        try:
            p = subprocess.run(
                build_argv(template, folder.path, out), env=dict(env), capture_output=True, text=True, timeout=timeout
            )
            code, err = p.returncode, p.stderr[-500:]
        except subprocess.TimeoutExpired:
            code, err = -1, "timed out"
        return RunResult(collect_output(out), code, err, time.monotonic() - t0, out)
