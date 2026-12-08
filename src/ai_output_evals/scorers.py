"""Deterministic, label-free scorers. Pure Python, no network. Only ``wer`` needs the optional ``jiwer``, imported inside it.

Every scorer has a name and a version. Bump the version whenever its definition changes, so numbers
produced by different definitions are never compared (``ai-output-evals compare`` refuses to).
Formulas, limits and the prior work each one follows are in docs/scorers.md.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .text import (
    Vocabulary,
    content_words,
    drop_fixed_lines,
    is_number,
    levenshtein,
    numbers,
    sentence_language,
    sentences,
    words,
)

GROUNDING_THRESHOLD = 0.8


@dataclass
class Case:
    """What a scorer may know about a case. Missing pieces make the scorers that need them skip."""

    language: str = "en"
    sources_text: str = ""
    slide_count: int | None = None
    terms: list[str] = field(default_factory=list)
    questions: list[dict[str, Any]] = field(default_factory=list)  # {"id", "text", "answerable"}
    expected_structure: dict[str, int] | None = None
    fixed_lines: list[str] = field(default_factory=list)  # lines the program writes in every note
    reference_transcript: str | None = None  # what was said, for the word error rate
    answer_key: dict[str, list[str]] | None = None  # question id -> accepted answers; loaded from answer_key.json
    answer_key_sha256: str | None = None  # SHA-256 of that file; None when there is none

    def __post_init__(self) -> None:
        # A term with no words matches the empty window and would always score as correct.
        for term in self.terms:
            if not isinstance(term, str) or not words(term):
                raise ValueError(f"every term must be text with at least one word; got {term!r}")
        if self.answer_key is not None:
            check_answer_key(self.answer_key, self.questions)


def check_answer_key(key: Any, questions: list[dict[str, Any]]) -> None:
    """Raise ValueError unless ``key`` maps ids of answerable questions to non-empty lists of texts with words.

    A text with no words matches the empty window, so every non-empty answer would count as right.
    """
    if not isinstance(key, dict):
        raise ValueError("an answer key must be an object of question id to a list of accepted answers")
    answerable = {q.get("id"): bool(q.get("answerable")) for q in questions}
    for qid, accepted in key.items():
        if qid not in answerable:
            raise ValueError(f"{qid!r} is not a question in case.json")
        if not answerable[qid]:
            raise ValueError(f"{qid!r} is not answerable, so it cannot have an accepted answer")
        if (
            not isinstance(accepted, list)
            or not accepted
            or not all(isinstance(a, str) and words(a) for a in accepted)
        ):
            raise ValueError(f"{qid!r} must be a non-empty list of texts with at least one word each")


@dataclass
class Output:
    note: str = ""
    answers: list[dict[str, Any]] = field(default_factory=list)  # {"id", "answer", "open"}
    transcript: str = ""  # what a speech engine heard


@dataclass(frozen=True)
class ScoreResult:
    name: str
    version: str
    value: float | None
    details: dict[str, Any]
    higher_is_better: bool


@dataclass(frozen=True)
class Scorer:
    name: str
    version: str
    higher_is_better: bool
    fn: Callable[[Case, Output], tuple[float | None, dict[str, Any]]]

    def __call__(self, case: Case, out: Output) -> ScoreResult:
        value, details = self.fn(case, out)
        return ScoreResult(self.name, self.version, value, details, self.higher_is_better)


# ---------------------------------------------------------------- named items


def _base(word: str) -> str:
    for suffix in ("'s", "’s"):
        if word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _unsupported_items(sentence: str, vocab: Vocabulary, source_numbers: set[str]):
    """Numbers, names and acronyms in one sentence that the sources lack.

    A name is a capitalised word that is not the first word of the sentence. An acronym is a word of
    two or more capitals. Sentence-initial words are skipped because capitalisation proves nothing there.
    """
    toks = words(sentence)
    miss_numbers, miss_names, miss_acronyms = [], [], []
    for i, tok in enumerate(toks):
        if is_number(tok):
            if tok not in source_numbers:
                miss_numbers.append(tok)
            continue
        tok = _base(tok)
        if len(tok) >= 2 and tok.isupper():
            if not vocab.has(tok):
                miss_acronyms.append(tok)
        elif i > 0 and tok[0].isupper() and len(tok) >= 2:
            if not vocab.has(tok):
                miss_names.append(tok)
    return miss_numbers, miss_names, miss_acronyms


def _case_vocab(case: Case) -> tuple[Vocabulary, set[str]]:
    return Vocabulary(case.sources_text, case.language), set(numbers(case.sources_text))


# ------------------------------------------------------------------ scorers


def _windows(tokens: list[str], n: int) -> list[list[str]]:
    return [tokens[i : i + n] for i in range(len(tokens) - n + 1)]


def _contains_phrase(out_tokens: list[str], phrase_tokens: list[str], language: str, letters_only: bool = False) -> bool:
    """True when the phrase's words are a run of consecutive output words (both lower-cased).

    A Swedish one-word phrase of four or more characters also matches inside a longer output word;
    with ``letters_only`` the phrase must be all letters (``questions``: key 1000 is not found in 10000).
    Shared by ``terms`` and ``questions``.
    """
    if any(w == phrase_tokens for w in _windows(out_tokens, len(phrase_tokens))):
        return True
    if language == "sv" and len(phrase_tokens) == 1 and len(phrase_tokens[0]) >= 4:
        if letters_only and not phrase_tokens[0].isalpha():
            return False
        return any(phrase_tokens[0] in tok for tok in out_tokens)
    return False


def _terms(case: Case, out: Output):
    if not case.terms:
        return None, {"skipped": "case lists no domain terms"}
    out_tokens = [w.lower() for w in words(out.note)]
    correct, missing, misspelled = [], [], {}
    for term in case.terms:
        t_tokens = [w.lower() for w in words(term)]
        n = len(t_tokens)
        windows = _windows(out_tokens, n)
        if _contains_phrase(out_tokens, t_tokens, case.language):
            correct.append(term)
            continue
        target = " ".join(t_tokens)
        allowed = 1 if len(target) < 8 else 2
        best = None
        for w in windows:
            d = levenshtein(" ".join(w), target)
            if 0 < d <= allowed and (best is None or d < best[0]):
                best = (d, " ".join(w))
        if best:
            misspelled[term] = best[1]
        else:
            missing.append(term)
    value = len(correct) / len(case.terms)
    return value, {"correct": correct, "misspelled": misspelled, "missing": missing}


def _grounding(case: Case, out: Output):
    if not case.sources_text.strip():
        return None, {"skipped": "case has no sources"}
    vocab, src_numbers = _case_vocab(case)
    grounded, ungrounded = 0, []
    for s in sentences(drop_fixed_lines(out.note, case.fixed_lines)):
        cw = content_words(s, case.language)
        if not cw:
            continue
        share = sum(vocab.has(w) for w in cw) / len(cw)
        bad = sum(_unsupported_items(s, vocab, src_numbers), [])
        if share >= GROUNDING_THRESHOLD and not bad:
            grounded += 1
        else:
            ungrounded.append(s)
    total = grounded + len(ungrounded)
    if total == 0:
        return None, {"skipped": "output has no sentences with content words"}
    return grounded / total, {"grounded": grounded, "evaluated": total, "ungrounded": ungrounded}


def _unsupported(case: Case, out: Output):
    if not case.sources_text.strip():
        return None, {"skipped": "case has no sources"}
    vocab, src_numbers = _case_vocab(case)
    nums, names, acros = [], [], []
    for s in sentences(drop_fixed_lines(out.note, case.fixed_lines)):
        a, b, c = _unsupported_items(s, vocab, src_numbers)
        nums += a
        names += b
        acros += c
    dedupe = lambda xs: list(dict.fromkeys(xs))
    nums, names, acros = dedupe(nums), dedupe(names), dedupe(acros)
    return float(len(nums) + len(names) + len(acros)), {
        "numbers": nums,
        "names": names,
        "acronyms": acros,
    }


def _language(case: Case, out: Output):
    decided, other = 0, []
    undecided = 0
    for s in sentences(drop_fixed_lines(out.note, case.fixed_lines)):
        lang = sentence_language(s)
        if lang is None:
            undecided += 1
            continue
        decided += 1
        if lang != case.language:
            other.append({"sentence": s, "language": lang})
    if decided == 0:
        return None, {"skipped": "no sentence is clearly in a supported language", "undecided": undecided}
    return (decided - len(other)) / decided, {
        "decided": decided,
        "undecided": undecided,
        "other_language": other,
    }


def _wer(case: Case, out: Output):
    if case.reference_transcript is None:
        return None, {"skipped": "case has no reference transcript"}
    reference = " ".join(w.casefold() for w in words(case.reference_transcript))
    if not reference:
        return None, {"skipped": "reference transcript has no words"}
    hypothesis = " ".join(w.casefold() for w in words(out.transcript))
    import jiwer  # optional extra; load_case refuses a case that needs it when it is missing

    if not hypothesis:
        # jiwer refuses an empty hypothesis in some versions; every reference word is deleted.
        n = len(reference.split())
        return 1.0, {"substitutions": 0, "deletions": n, "insertions": 0, "reference_words": n}
    r = jiwer.process_words(reference, hypothesis)
    n = r.substitutions + r.deletions + r.hits
    return (r.substitutions + r.deletions + r.insertions) / n, {
        "substitutions": r.substitutions,
        "deletions": r.deletions,
        "insertions": r.insertions,
        "reference_words": n,
    }


def _questions(case: Case, out: Output):
    if not case.questions:
        return None, {"skipped": "case lists no questions"}
    by_id = {a.get("id"): a for a in out.answers}
    key = case.answer_key or {}
    ok, checked, unchecked, wrong = 0, 0, [], []
    for q in case.questions:
        a = by_id.get(q["id"], {})
        text = "" if a.get("answer") is None else str(a["answer"])
        answered = bool(text.strip()) and not a.get("open", False)
        if not q["answerable"]:
            if answered:
                wrong.append({"id": q["id"], "problem": "invented_answer"})
            else:
                ok += 1
        elif q["id"] in key:
            checked += 1
            if not answered:
                wrong.append({"id": q["id"], "problem": "missed_answer"})
                continue
            out_tokens = [w.lower() for w in words(text)]
            if any(_contains_phrase(out_tokens, [w.lower() for w in words(k)], case.language, letters_only=True)
                for k in key[q["id"]]):
                ok += 1
            else:
                wrong.append(
                    {"id": q["id"], "problem": "wrong_answer", "answer": text, "accepted": list(key[q["id"]])}
                )
        else:
            unchecked.append(q["id"])
            if answered:
                ok += 1
            else:
                wrong.append({"id": q["id"], "problem": "missed_answer"})
    details: dict[str, Any] = {
        "matched": ok,
        "total": len(case.questions),
        "checked": checked,
        "unchecked": unchecked,
        "wrong": wrong,
    }
    if case.answer_key_sha256:
        details["key_sha256"] = case.answer_key_sha256
    return ok / len(case.questions), details


_CITATION = re.compile(
    r"\[\s*(?:slides?|bild(?:er)?|sid(?:a|or)|pages?|p|s)\.?\s*"
    r"(\d+(?:\s*[-–]\s*\d+)?(?:\s*(?:,|and|och)\s*\d+(?:\s*[-–]\s*\d+)?)*)\s*\]",
    re.I,
)


def citation_numbers(text: str) -> list[int]:
    nums: list[int] = []
    for m in _CITATION.finditer(text):
        nums += [int(n) for n in re.findall(r"\d+", m.group(1))]
    return nums


def _citations(case: Case, out: Output):
    if case.slide_count is None:
        return None, {"skipped": "case gives no slide or page count"}
    cited = citation_numbers(out.note)
    if not cited:
        return None, {"skipped": "output cites nothing", "total": 0}
    invalid = [n for n in cited if not 1 <= n <= case.slide_count]
    return (len(cited) - len(invalid)) / len(cited), {"total": len(cited), "invalid": invalid}


def count_structure(text: str) -> dict[str, int]:
    lines = text.splitlines()
    return {
        "headings": sum(bool(re.match(r"\s*#+\s", l)) for l in lines),
        "bullets": sum(bool(re.match(r"\s*[-*+]\s", l)) for l in lines),
        "citations": len(citation_numbers(text)),
    }


def _structure(case: Case, out: Output):
    if not case.expected_structure:
        return None, {"skipped": "case gives no expected structure"}
    found = count_structure(out.note)
    tp = sum(min(found.get(k, 0), e) for k, e in case.expected_structure.items())
    n_found = sum(found.get(k, 0) for k in case.expected_structure)
    n_exp = sum(case.expected_structure.values())
    abs_err = sum(abs(found.get(k, 0) - e) for k, e in case.expected_structure.items())
    precision = tp / n_found if n_found else (1.0 if n_exp == 0 else 0.0)
    recall = tp / n_exp if n_exp else 1.0
    f1 = 2 * tp / (n_found + n_exp) if (n_found + n_exp) else 1.0
    return f1, {
        "precision": precision,
        "recall": recall,
        "abs_count_error": abs_err,
        "found": {k: found.get(k, 0) for k in case.expected_structure},
        "expected": dict(case.expected_structure),
    }


def _structure_error(case: Case, out: Output):
    value, details = _structure(case, out)
    if value is None:
        return None, details
    return float(details["abs_count_error"]), details


SCORERS: dict[str, Scorer] = {
    s.name: s
    for s in (
        Scorer("terms", "1", True, _terms),
        Scorer("grounding", "2", True, _grounding),
        Scorer("unsupported", "2", False, _unsupported),
        Scorer("language", "1", True, _language),
        Scorer("wer", "1", False, _wer),
        Scorer("questions", "2", True, _questions),
        Scorer("citations", "1", True, _citations),
        Scorer("structure_f1", "1", True, _structure),
        Scorer("structure_error", "1", False, _structure_error),
    )
}


def score_all(case: Case, out: Output) -> dict[str, ScoreResult]:
    return {name: s(case, out) for name, s in SCORERS.items()}


def round6(x: float) -> float:
    return math.floor(x * 1e6 + 0.5) / 1e6
