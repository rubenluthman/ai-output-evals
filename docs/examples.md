# Example set

`examples/bergman` holds six cases: *The Seventh Seal* (*Det sjunde inseglet*, 1957), *Wild Strawberries* (*Smultronstället*, 1957) and *Persona* (1966), each in English and Swedish. All texts are original and written for this repository. They quote no dialogue or screenplay and use no stills.

Each case folder has:

- `transcript.txt` and `slides.md`: a short invented talk and four slides. These are the sources. The transcript is also the case's `reference_transcript`, so the replay program emits it as the speech engine's `transcript`.
- `reference.md`: the reference note, one heading and six cited bullets, using only what the sources say.
- `variants.json`: planted errors. Each variant edits the reference output in one place. `python -m ai_output_evals.replay {case} {out} --variant NAME` emits it.
- `expected.json`: the expected score of every scorer on the reference note and on every variant.
- `case.json`: terms, two questions (one the sources cannot answer), slide count and expected structure.
- `answer_key.json`: the accepted answer to the answerable question (the name of the person the sources give).

## Planted errors

| Variant | What changes | What it shows |
|---|---|---|
| `wrong_year` | A year the sources contradict | `unsupported` lists the year, `grounding` drops by one sentence |
| `invented_name` | A person who is not in the sources | `unsupported` lists the name |
| `misspelled_title` | A title in the heading misspelled | `terms` reports a misspelling |
| `unsupported_claim` | A sentence the sources do not support | `grounding` drops; `unsupported` only when it names something new |
| `wrong_language` | One bullet translated into the other language | `language` drops, `grounding` drops by one sentence |
| `bad_citation` | A citation to a slide that does not exist | `citations` drops |
| `missing_bullet` | A point left out | `structure_f1` and `structure_error` change |
| `misheard_word` | One word of the transcript replaced by another (`transcript_replace`) | `wer` is 1 / reference words |
| `dropped_words` | Two words of the transcript removed | `wer` is 2 / reference words |
| `answered_unanswerable` | An answer to the question the sources cannot answer | `questions` drops to 0.5 |
| `wrong_answer` | A wrong answer to the answerable question, naming another person from the sources | `questions` drops to 0.5 (`wrong_answer`) |
| `repeated_question` | Each answer repeats its question | `questions` drops to 0: q1 is wrong against the key, q2 is answered but unanswerable |

## Facts

Every fact in the sources was checked against a reference page for each film (year, cast and characters, cinematographer, composer, production company, filming locations, festival prizes). The error variants add claims that are false or absent from the sources, and are labelled as such in `variants.json`.

## Expected scores

The expected scores were worked out by hand from the scorer definitions in [scorers.md](scorers.md), not copied from program output. The reference note of each case scores 1 on every ratio and 0 on both counts. Each variant changes one sentence, so its scores follow from that sentence: grounding falls from 7/7 to 6/7 (0.857143) when one of seven sentences fails, `terms` falls to 3/5 or 4/5 when titles are misspelled, `citations` to 5/6 when one of six points to a missing slide, and so on. `wer` is 0 wherever the transcript is untouched. The transcripts have 119 to 161 words by the word rule of [scorers.md](scorers.md). One word substituted gives 1/N and two words removed give 2/N, where N is the reference word count: 1/123 = 0.00813 and 2/123 = 0.01626 (`persona-en`), 1/120 and 2/120 (`persona-sv`), 1/161 and 2/161 (`seventh-seal-en`), 1/147 and 2/147 (`seventh-seal-sv`), 1/124 and 2/124 (`wild-strawberries-en`), 1/119 and 2/119 (`wild-strawberries-sv`), each rounded to six places. `tests/test_examples.py` asserts the exact values.

Two hand-worked values differed from a first guess and were corrected before the test passed: a planted year must not occur elsewhere in the sources, and replacing the sentence that carries a domain term also removes the term, which lowers `terms`.
