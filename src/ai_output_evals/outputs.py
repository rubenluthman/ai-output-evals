"""Kept outputs and rescoring. Pure Python: no program runs and no key is read.

``baseline --keep-outputs`` writes the outputs of a run to their own file, so a later release can score
the same outputs again with ``rescore``. The file is opt-in because a baseline of real recordings must
never pick up private outputs by default (ADR-0002).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from . import __version__
from .compare import CompareError, RUN_SCHEMA
from .runner import CaseFolder, find_cases
from .scorers import Output, score_all

OUTPUTS_SCHEMA = "ai-output-evals-outputs-1"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_outputs(run: dict[str, Any]) -> dict[str, Any]:
    """One entry per row that has an output; rows whose program failed carry none and are left out."""
    if run.get("schema") != RUN_SCHEMA:
        raise CompareError("not an ai-output-evals run file")
    entries = []
    for r in run["rows"]:
        if r.get("error"):
            continue
        if not isinstance(r.get("output"), dict):
            raise CompareError(
                f"row {r['case']} repeat {r.get('repeat')} has no output; the run file is from a release that did not keep outputs, run again"
            )
        entries.append(
            {
                "condition": r.get("condition", ""),
                "case": r["case"],
                "repeat": r.get("repeat"),
                "output": r["output"],
                "provenance": r.get("provenance"),
            }
        )
    if not entries:
        raise CompareError("the run has no outputs to keep")
    entries.sort(key=lambda e: (e["condition"], e["case"], e["repeat"] or 0))
    return {
        "schema": OUTPUTS_SCHEMA,
        "ai_output_evals_version": __version__,
        "held_out": bool(run.get("held_out")),
        "entries": entries,
    }


def dump(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def load_outputs(path: str | Path) -> tuple[dict[str, Any], str]:
    """The parsed file and the SHA-256 of its bytes."""
    raw = Path(path).read_bytes()
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise CompareError(f"{path} is not valid JSON: {e}") from None
    if not isinstance(data, dict) or data.get("schema") != OUTPUTS_SCHEMA:
        raise CompareError(f"{path} is not an ai-output-evals outputs file")
    return data, sha256_bytes(raw)


def rescore(
    outputs: dict[str, Any], digest: str, cases: str | Path, baseline: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Score every kept output with this release's scorers.

    Returns the run rows, and the ids of the cases left out because they have moved to the other set
    since the outputs were kept (ADR-0005).
    """
    if baseline is not None:
        kept = baseline.get("outputs")
        if not isinstance(kept, dict) or not kept.get("sha256"):
            raise CompareError("the baseline does not record an outputs file")
        if kept["sha256"] != digest:
            raise CompareError(
                f"the outputs file differs from the one the baseline records ({kept.get('file', '?')}): "
                f"sha256 {digest[:12]} instead of {str(kept['sha256'])[:12]}"
            )
    folders: dict[str, CaseFolder] = {f.id: f for f in find_cases(cases)}
    rows = []
    moved: set[str] = set()
    held_out = bool(outputs.get("held_out"))
    for e in outputs["entries"]:
        label = f"{e['case']} repeat {e.get('repeat')}"
        folder = folders.get(e["case"])
        if folder is None:
            raise CompareError(f"{label}: no case {e['case']!r} under {cases}")
        # Moving a case edits its case.json, so this comes before the check of its hash.
        if folder.held_out != held_out:
            moved.add(e["case"])
            continue
        want = (e.get("provenance") or {}).get("input_sha256")
        if not isinstance(want, dict):
            raise CompareError(f"{label}: no input_sha256 in the provenance, so the case cannot be checked")
        if want != folder.input_sha256:
            changed = sorted(n for n in set(want) | set(folder.input_sha256) if want.get(n) != folder.input_sha256.get(n))
            raise CompareError(f"{label}: the case changed since the output was kept ({', '.join(changed)})")
        raw = e["output"]
        results = score_all(
            folder.case, Output(raw.get("note") or "", list(raw.get("answers") or []), str(raw.get("transcript") or ""))
        )
        rows.append(
            {
                "case": e["case"],
                "condition": e.get("condition", ""),
                "repeat": e.get("repeat"),
                "scores": {n: r.value for n, r in results.items() if r.value is not None},
                "versions": {n: r.version for n, r in results.items()},
                "details": {n: r.details for n, r in results.items()},
                "provenance": e.get("provenance"),
                "error": None,
                "output": raw,
                "answer_key_sha256": folder.case.answer_key_sha256,
                # The provenance describes the program run and the scorers of that time; this row's
                # scores come from the release named here, with the versions in "versions".
                "rescored_with": __version__,
            }
        )
    return rows, sorted(moved)
