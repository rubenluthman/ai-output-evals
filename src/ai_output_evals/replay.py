"""A program that replays recorded outputs. It is the ``replay`` provider and the self-test fake.

    python -m ai_output_evals.replay {case} {out} [--variant NAME]

With no variant (or ``reference``) it emits the case's reference note and the expected answers. A variant
is a named edit of that output listed in the case's ``variants.json``; it exists to plant a known error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def build_output(case_dir: Path, variant: str) -> dict:
    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    note = (case_dir / case["reference"]).read_text(encoding="utf-8")
    answers = [dict(a) for a in case.get("reference_answers", [])]
    transcript = (
        (case_dir / case["reference_transcript"]).read_text(encoding="utf-8")
        if case.get("reference_transcript")
        else ""
    )
    if variant != "reference":
        spec = json.loads((case_dir / "variants.json").read_text(encoding="utf-8"))[variant]
        for old, new in spec.get("replace", []):
            if old not in note:
                raise SystemExit(f"variant {variant}: text to replace not found: {old!r}")
            note = note.replace(old, new, 1)
        for old, new in spec.get("transcript_replace", []):
            if old not in transcript:
                raise SystemExit(f"variant {variant}: transcript text to replace not found: {old!r}")
            transcript = transcript.replace(old, new, 1)
        for a in answers:
            a.update(spec.get("answers", {}).get(a["id"], {}))
    return {
        "note": note,
        "answers": answers,
        "transcript": transcript,
        "meta": {
            "git_commit": "replay",
            "model": "replay",
            "prompt_hash": None,
            "seed": None,
            "temperature": None,
            "input_tokens": 0,
            "output_tokens": 0,
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ai_output_evals.replay")
    ap.add_argument("case")
    ap.add_argument("out")
    ap.add_argument("--variant", default=os.environ.get("AI_OUTPUT_EVALS_VARIANT", "reference"))
    a = ap.parse_args(argv)
    result = build_output(Path(a.case), a.variant)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "output.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
