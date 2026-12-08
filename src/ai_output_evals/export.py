"""Turn Inspect logs into the tidy run file of ai-output-evals: one row per case, condition and repeat."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .compare import RUN_SCHEMA
from .scorers import SCORERS


def rows_from_log(log) -> list[dict[str, Any]]:
    rows = []
    for s in log.samples or []:
        score = (s.scores or {}).get("output_evals")
        meta = (score.metadata or {}) if score else {}
        value = score.value if score and isinstance(score.value, dict) else {}
        rows.append(
            {
                "case": str(s.id),
                "condition": (s.metadata or {}).get("condition", ""),
                "repeat": s.epoch,
                "scores": dict(value),
                "versions": meta.get("versions", {}),
                "details": meta.get("details", {}),
                "provenance": meta.get("provenance"),
                "error": meta.get("error"),
                "output": (s.metadata or {}).get("output"),
            }
        )
    return rows


def write_run(
    rows: list[dict[str, Any]], path: str | Path, held_out: bool = False, left_out: Sequence[str] = ()
) -> dict[str, Any]:
    run = {
        "schema": RUN_SCHEMA,
        "ai_output_evals_version": __version__,
        "scorer_versions": {n: s.version for n, s in SCORERS.items()},
        "held_out": held_out,
        "left_out": sorted(left_out),
        "rows": sorted(rows, key=lambda r: (r["condition"], r["case"], r["repeat"])),
    }
    Path(path).write_text(json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return run
