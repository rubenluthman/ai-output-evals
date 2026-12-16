"""Shared text handling: tokens, sentences, stopwords and word matching for English and Swedish."""

from __future__ import annotations

import re

_EN_STOP = """
a about above after again against all also am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further had has have having he her here
hers him his how i if in into is it its just me more most my no nor not now of off on once only or other our
out over own same she should so some such than that the their them then there these they this those through
to too under until up very was we were what when where which while who whom why will with would you your
""".split()

_SV_STOP = """
och att det som en är på för med av den till inte har de ett om men var jag sig från vi så kan av nu när i
han hon vid då det här där ut upp in efter över under mot utan man mycket alla andra denna detta dessa
sin sitt sina sedan eller blev bli blir vara varit hade ska skulle skall kunde bara också redan eller
hur vad vem vilken vilket vilka dem dig mig oss er ni du dom mina min mitt vår vårt våra deras hans hennes
den dess samma själv bland genom mellan därför medan innan mer mest några något ingen inget
""".split()

STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(_EN_STOP),
    "sv": frozenset(_SV_STOP),
}

# Words that are stopwords in exactly one language, for telling languages apart.
_UNIQUE_STOPWORDS: dict[str, frozenset[str]] = {
    lang: frozenset(w for w in stop if not any(w in other for l, other in STOPWORDS.items() if l != lang))
    for lang, stop in STOPWORDS.items()
}

# A word is letters (including å ä ö and other accented letters), optionally with inner hyphens or apostrophes.
# `words` turns a curly apostrophe into a straight one first, so both spell the same word.
_WORD = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+(?:[-'][^\W\d_]+)*")
_CITATION = re.compile(r"\[[^\]]*\]")
_LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.M)
_HEADING_MARK = re.compile(r"^\s*#+\s*", re.M)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=\S)|\n+")


def stopwords_for(lang: str) -> frozenset[str]:
    try:
        return STOPWORDS[lang]
    except (KeyError, TypeError):
        raise ValueError(f"unsupported language {lang!r}; supported: {', '.join(sorted(STOPWORDS))}") from None


def strip_markup(text: str) -> str:
    """Remove citation markers, list markers, heading marks and emphasis characters."""
    text = _CITATION.sub(" ", text or "")
    text = _LIST_MARKER.sub("", text)
    text = _HEADING_MARK.sub("", text)
    return text.replace("*", "").replace("_", " ")


def _line_key(line: str) -> str:
    """A line without heading marks, list markers, surrounding spaces, surrounding bold marks and one trailing colon
    (inside or outside the bold), lower-cased, with a curly apostrophe read as a straight one."""
    line = _LIST_MARKER.sub("", line.strip().replace("\u2019", "'"))
    line = _HEADING_MARK.sub("", line).strip()
    colon = line.endswith(":")
    if colon:
        line = line[:-1].rstrip()
    if len(line) > 4 and line[:2] in ("**", "__") and line.endswith(line[:2]):
        line = line[2:-2].strip()
        if not colon and line.endswith(":"):
            line = line[:-1].rstrip()
    return line.casefold()


def drop_fixed_lines(text: str, fixed_lines: list[str]) -> str:
    """Remove every line that equals a fixed line, ignoring heading marks, list markers, bold marks, a trailing colon, spaces and case.

    Only whole lines match. A line that merely contains a fixed line stays.
    """
    keys = {_line_key(f) for f in fixed_lines or []} - {""}
    if not keys:
        return text or ""
    return "\n".join(l for l in (text or "").splitlines() if _line_key(l) not in keys)


def sentences(text: str) -> list[str]:
    """Split on sentence-final punctuation followed by whitespace, and on line breaks."""
    parts = _SENTENCE_END.split(strip_markup(text))
    return [p.strip() for p in parts if p and p.strip()]


def words(text: str) -> list[str]:
    return _WORD.findall((text or "").replace("\u2019", "'"))


def is_number(token: str) -> bool:
    return token[0].isdigit()


def content_words(text: str, lang: str) -> list[str]:
    """Lower-cased words that are not stopwords, not numbers and at least three letters long."""
    stop = stopwords_for(lang)
    return [
        w.lower()
        for w in words(text)
        if not is_number(w) and w.lower() not in stop and len(w) >= 3
    ]


def sentence_language(sentence: str) -> str | None:
    """The language with most stopword hits in the sentence, or None when the top count is tied (zero included).

    Words that are stopwords in more than one language are left out.
    """
    toks = [w.lower() for w in words(sentence)]
    hits = sorted(((sum(t in stop for t in toks), lang) for lang, stop in _UNIQUE_STOPWORDS.items()), reverse=True)
    if len(hits) > 1 and hits[0][0] == hits[1][0]:
        return None
    return hits[0][1] if hits and hits[0][0] > 0 else None


def numbers(text: str) -> list[str]:
    return [w for w in words(text) if is_number(w)]


class Vocabulary:
    """The set of words in the sources, with the matching rule for one language.

    English matches exactly after lower-casing, plus a trailing "s". Swedish also matches by
    containment: a word matches a source word when one contains the other and the shorter one
    has at least four letters, so "regissör" matches "filmregissören".
    """

    def __init__(self, source_text: str, lang: str):
        self.lang = lang
        self.tokens = {w.lower() for w in words(source_text)}
        self._long = [t for t in self.tokens if len(t) >= 4]

    def has(self, word: str) -> bool:
        w = word.lower()
        if w in self.tokens:
            return True
        if self.lang == "en":
            return (w.endswith("s") and w[:-1] in self.tokens) or (w + "s") in self.tokens
        if len(w) >= 4:
            for t in self._long:
                if w in t or t in w:
                    return True
        return False


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]
