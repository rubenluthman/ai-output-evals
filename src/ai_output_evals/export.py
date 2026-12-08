"""Turn Inspect logs into the tidy run file of ai-output-evals: one row per case, condition and repeat."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .compare import RUN_SCHEMA
from .scorers import SCORERS


NOT_RUN = "not run: the run stopped after an error"


def rows_from_log(log) -> list[dict[str, Any]]:
    """One row per case and repeat the log's task asked for, including those Inspect never started.

    A sample that raised has no score, so its error comes from the sample itself. Inspect stops a run at
    the first such error, so cases after it are missing from the log; they get a row marked ``NOT_RUN``.
    """
    rows = []
    seen = set()
    for s in log.samples or []:
        score = (s.scores or {}).get("output_evals")
        meta = (score.metadata or {}) if score else {}
        value = score.value if score and isinstance(score.value, dict) else {}
        seen.add((str(s.id), s.epoch))
        rows.append(
            {
                "case": str(s.id),
                "condition": (s.metadata or {}).get("condition", ""),
                "repeat": s.epoch,
                "scores": dict(value),
                "versions": meta.get("versions", {}),
                "details": meta.get("details", {}),
                "provenance": meta.get("provenance"),
                "answer_key_sha256": meta.get("answer_key_sha256"),
                "error": meta.get("error") or (s.error.message if s.error else None),
                "output": (s.metadata or {}).get("output"),
            }
        )
    condition = (log.eval.metadata or {}).get("ai_output_evals_condition", "")
    for case in log.eval.dataset.sample_ids or []:
        for repeat in range(1, (log.eval.config.epochs or 1) + 1):
            if (str(case), repeat) not in seen:
                rows.append(
                    {
                        "case": str(case),
                        "condition": condition,
                        "repeat": repeat,
                        "scores": {},
                        "versions": {},
                        "details": {},
                        "provenance": None,
                        "answer_key_sha256": None,
                        "error": NOT_RUN,
                        "output": None,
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
