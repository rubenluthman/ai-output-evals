# Scorers

Every scorer is deterministic, free, offline and label-free: it needs the case's sources and the program's output, nothing else (`wer` needs the optional `jiwer`). Each has a name and a version; the version changes whenever the definition changes, and numbers from different versions are never compared. `grounding` and `unsupported` are version `5`; `questions` is version `3`; `terms`, `language` and `wer` are version `2`; the others are version `1`.

Text handling is shared. Words are runs of letters (including å, ä, ö and other accented letters), which may hold inner hyphens and apostrophes, or runs of digits. A curly apostrophe (’) reads as a straight one ('), so *O’Neill* and *O'Neill* are the same word; words listed in score details, such as `unsupported`'s names, show the straight form, while quoted sentences keep the note's own text. Content words are lower-cased words of three or more letters that are not stopwords for the language (`en` or `sv`) and not numbers. Sentences end at `.`, `!` or `?` followed by whitespace, and at line breaks. Citation markers, list markers and heading marks are removed first.

**Word matching.** English matches a word to a source word exactly, or with a trailing "s" added or removed. Swedish also matches by containment: a word matches a source word when one contains the other and the shorter has at least four letters, so *regissör* matches *filmregissören* and *film* matches *filmen*. Containment is lenient by design because Swedish forms compounds freely; it also means *film* matches *Filmindustri*.

**Named items.** A *name* is a capitalised word of two or more letters that is not the first word of its sentence. An *acronym* is a word of two or more capitals. A *number* is a run of digits. The first word of a sentence is skipped because a capital there proves nothing.

**Fixed lines.** A case may list `fixed_lines`: lines the program writes in every note, such as its section headings. Before `grounding`, `unsupported` and `language` read the note, they drop each note line that equals a listed line. A line equals a listed line when the two are the same after removing heading marks (`#`), list markers (`-`, `*`, `+`, `1.`), surrounding bold marks (`**`, `__`), one trailing colon (inside or outside the bold marks) and surrounding spaces, ignoring case, with a curly apostrophe (’) read as a straight one ('). Only whole lines match: a line that merely contains a listed line, and a heading not in the list, are still checked. The other scorers read the note unchanged.

## Terms

Score name: `terms`. Version `2`.

Share of the case's domain terms that appear spelled right. Higher is better. Skipped when the case lists no terms. A case whose terms include one without a word, such as an empty or punctuation-only entry, is refused when it loads.

- Each term is compared with every window of the same number of words in the output, ignoring case.
- *Correct*: a window equals the term (a Swedish single word of four or more characters, with any hyphens and apostrophes inside it counted, also counts when contained in a longer output word; a number does not, so the term *1000* is not found in *10000*).
- *Misspelled*: no exact match, but a window is within edit distance 1 (terms shorter than eight characters) or 2 (longer) of the term. The found spelling is reported.
- *Missing*: anything else.
- Value = correct / number of terms. Details list the three groups.

Limit: a term found only as part of a longer wrong word is missing, not misspelled. A term that is a common word (for example *Alma*) matches wherever the word appears.

## Grounding

Score name: `grounding`. Version `5`.

Share of the output's sentences that the sources support. Higher is better. Skipped when the case has no sources, or the output has no sentence with content words.

- A sentence is *grounded* when at least 80 % of its content words are found in the sources and none of its numbers, names or acronyms is missing from them.
- Sentences without content words (for example "It is.") are not counted.
- Lines matching the case's `fixed_lines` are dropped first (see Fixed lines above).
- Value = grounded sentences / counted sentences. Details list the ungrounded sentences.

Prior work: the idea of checking that entities in a summary occur in its source is entity precision from Nan et al., *Entity-level Factual Consistency of Abstractive Text Summarization* (EACL 2021). The overlap between output and source words follows the extractive coverage idea of Grusky et al., *Newsroom* (NAACL 2018). Limits: this is a word-set check, not the fragment-level coverage and density of Grusky et al., and it does not read meaning. A sentence that reuses source words to say something the source does not say passes. A correct paraphrase with different words fails. It finds unsupported words, not unsupported claims.

## Unsupported items

Score name: `unsupported`. Version `5`.

Count of numbers, names and acronyms in the output that the sources lack. Lower is better. Skipped when the case has no sources.

- Lines matching the case's `fixed_lines` are dropped first (see Fixed lines above).
- Numbers must appear in the sources as the same string. Names and acronyms use the word matching above.
- Value = distinct numbers + distinct names + distinct acronyms. Details list each group, for reading.

Limits: a name made of several words counts once per word. Capitalisation proves nothing at the start of a sentence, so a name there is not checked. Names the sources spell differently (a nickname) are flagged. It cannot see a wrong fact made of supported words.

## Language

Score name: `language`. Version `2`.

Share of the note's decided sentences that are in the case's language. Higher is better. Skipped when no sentence is decided.

- Lines matching the case's `fixed_lines` are dropped first, then the note is split into sentences.
- Per sentence, count its lower-cased words that are stopwords of each supported language (`en`, `sv`), leaving out words that are stopwords in more than one language (`i`, `in`, `under`). The sentence belongs to the language with most hits. A tie, zero hits included, leaves it *undecided*.
- Value = decided sentences in the case's language / decided sentences. Details: `decided`, `undecided` and `other_language`, a list of `{sentence, language}`.

It names a cause that `grounding` only shows as a low number: a Swedish case that gets an English note.

Prior work: the short-word method of Grefenstette, *Comparing two language identification schemes* (JADT 1995), which tells languages apart by their most common short words. Limits: a short bullet of names and numbers has no stopwords and stays undecided; a mixed sentence goes to whichever language has more stopwords; only languages with a stopword list can be told apart.

## Word error rate

Score name: `wer`. Version `2`. Lower is better.

How far a speech engine's transcript is from what was said, as the share of reference words it got wrong. Skipped when the case has no `reference_transcript`.

- Both texts go through the shared word rule, are lower-cased with `casefold()` and are joined with single spaces, so case and punctuation do not count.
- `jiwer.process_words` aligns the two word lists and counts substitutions (S), deletions (D) and insertions (I).
- Value = (S + D + I) / reference words. It can exceed 1. Details: `substitutions`, `deletions`, `insertions`, `reference_words`.
- An output with no transcript scores 1.0, because every reference word is deleted. It is not skipped, so an engine that writes nothing does not hide.

The `recordings` case field names the audio files. They are hashed in provenance and never read, so a comparison shows that two engines heard the same recordings.

Needs `jiwer`: the runner extra `[inspect]` brings it, and `pip install 'ai-output-evals[speech]'` adds it to the scorers alone. A case with `reference_transcript` is refused at load time when `jiwer` is missing, and `ai-output-evals check` reports it as invalid.

Prior work: word error rate as used in speech recognition evaluation, computed by `jiwer` (MIT licence), which runs on `rapidfuzz`. Limits: a number written as a word does not match the same number in digits (*five* against *5*); there is no check of speaker, timing or punctuation; a hyphenated or compound word is one word, so splitting it counts as an error.

## Questions

Score name: `questions`. Version `3`.

Share of the case's `?` questions that are right. Higher is better. Skipped when the case lists no questions.

- A question marked `answerable: false` (the sources cannot answer it) is right when left open. An answer counts as answered when its text is not empty and `open` is not true; a missing or `null` answer is empty. A question missing from the output counts as open.
- A question marked `answerable: true` and listed in the case's `answer_key.json` is right when it is answered and the answer contains an accepted answer. Answered with no match is `wrong_answer`; left open is `missed_answer`.
- An answerable question with no key is right when answered, as in version 1, and is listed in `unchecked`. The score checks only that it was answered.
- Value = right / questions. Details: `matched`, `total`, `checked` (answerable questions with a key), `unchecked` (ids), `wrong` (each `{id, problem}`; a `wrong_answer` also has `answer` and `accepted`; an unanswerable question that was answered is `invented_answer`) and, when the case has a key file, `key_sha256`.

**Answer key.** `answer_key.json` sits beside `case.json`: `{"q1": ["Liv Ullmann", "Ullmann"]}`, a question id to a non-empty list of accepted answers, each with at least one word. The ids must be answerable questions of the case. A malformed file is refused when the case loads, and a `Case` built in code with a malformed `answer_key` is refused the same way. The key is not part of the case's `input_sha256`, so a key can be corrected and the kept outputs rescored without a new run (ADR-0006). A program must not read it.

**Matching.** The answer's words and each accepted answer's words go through the shared word rule and are lower-cased. An accepted answer matches when its words appear as a run of consecutive words in the answer. A Swedish accepted answer of one word with four or more characters, with any hyphens and apostrophes inside it counted, also matches inside a longer answer word (*prästgård* in *prästgården*); a number, such as *1000*, matches only a whole word, not *10000*. Otherwise this is the rule `terms` uses for a correct term. An answer that repeats the question is simply wrong against a key, and counts as answered on an unanswerable question.

Prior work: Adlakha et al., *Evaluating Correctness and Faithfulness of Instruction-Following Models for Question Answering* (TACL 2024), find that token recall, the share of the reference answer's tokens found in the response, agrees with human judgement better than exact match for verbose answers and does not penalise extra words; this is its strict form (all tokens, in order). Kamalloo et al., *Evaluating Open-Domain Question Answering in the Era of Large Language Models* (ACL 2023), find that lexical matching against one gold answer misses correct answers worded differently, hence a list of accepted answers.

Limits: an answer that names the right person in a negation ("not Liv Ullmann") passes; an answer that lists every name in the sources passes; a misspelled or differently inflected name fails unless listed (an English possessive such as *Ullmann's* is one word); an answer in digits does not match a number in words; a question without a key is checked only for being answered.

## Citations

Score name: `citations`.

Share of citations that point to a slide or page that exists. Higher is better. Skipped when the case gives no `slide_count` or the output cites nothing.

- Recognised: `[slide 3]`, `[slides 2-4]`, `[slide 1, 2 and 5]`, and the Swedish and short forms `bild`, `bilder`, `sida`, `sidor`, `page`, `p`, `s`. A range counts both ends.
- A citation is valid when 1 ≤ number ≤ `slide_count`.
- Value = valid / all. Details list the invalid numbers.

Prior work: citation precision and recall are defined in Gao et al., *Enabling Large Language Models to Generate Text with Citations* (ALCE, EMNLP 2023), which also checks that the cited passage entails the claim with a trained model. This scorer checks only that the cited slide exists, not that it supports the sentence.

## Structure

Score names: `structure_f1` and `structure_error`.

Compare the counts of structure in the note with the case's `expected_structure`. Counted kinds: `headings` (lines starting with `#`), `bullets` (lines starting with `-`, `*` or `+`) and `citations` (see above).

- Per kind, true positives = min(found, expected). Summed over kinds: TP, found and expected.
- Precision = TP / found, recall = TP / expected, F1 = 2·TP / (found + expected). An empty found and expected is 1.
- `structure_f1` is the F1 (higher is better). `structure_error` is the sum over kinds of |found − expected| (lower is better). Details give precision, recall and both counts.

Limit: counts only. A note with the right number of bullets in the wrong order or with the wrong content scores 1.
