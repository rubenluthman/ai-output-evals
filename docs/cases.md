# Cases

How to write the cases `ai-output-evals` runs: the case folder, its optional answer key, and the held-out set.

## Case folder format

A case is a folder holding `case.json` and the files it names. `ai-output-evals run` accepts one case folder or a folder of them.

```json
{
  "id": "persona-en",
  "language": "en",
  "sources": ["transcript.txt", "slides.md"],
  "slide_count": 4,
  "terms": ["Persona", "Elisabet Vogler"],
  "questions": [
    {"id": "q1", "text": "Who plays Alma?", "answerable": true},
    {"id": "q2", "text": "Who played the doctor?", "answerable": false}
  ],
  "expected_structure": {"headings": 1, "bullets": 6, "citations": 6}
}
```

| Field | Meaning |
|---|---|
| `id` | Unique name of the case, across both sets. Required. `check` reports an id that two folders share, and `run` and `rescore` refuse it. |
| `language` | `en` or `sv`. Default `en`. |
| `sources` | Files the output must stay faithful to. Their text and SHA-256 are used by the scorers and recorded. |
| `slide_count` | Number of slides or pages a citation may point to. |
| `terms` | Domain terms that must appear, spelled right. |
| `questions` | Questions the program answers. `answerable: false` means the sources cannot answer it, so the right output leaves it open. |
| `expected_structure` | Expected counts of `headings`, `bullets` and `citations` in the note. |
| `fixed_lines` | Optional list of lines the program writes in every note, such as its section headings. `grounding`, `unsupported` and `language` skip a note line that equals a listed line, ignoring heading marks, list markers, surrounding bold marks, one trailing colon, surrounding spaces and case, with a curly apostrophe read as a straight one (see "Fixed lines" in [docs/scorers.md](scorers.md)). Only whole lines match. |
| `reference_transcript` | Optional. A file holding the exact words of a recording. The `wer` scorer compares the program's `transcript` with it. Needs `jiwer`, which the runner extra brings, or `pip install 'ai-output-evals[speech]'` with the scorers alone; a case that sets it is refused without it. |
| `recordings` | Optional list of audio file names. Hashed in provenance, never read, so a comparison shows that two speech engines heard the same audio. |
| `reference` | Optional. The reference note. Only the replay program reads it. |
| `held_out` | Optional. `true` puts the case in the held-out set, which `run` leaves out unless asked. Left out or `null`, the case is an everyday case. See [Held-out cases](#held-out-cases). |

A scorer whose input a case does not give is skipped for that case, not scored as zero.

### Answer key

A case folder may also hold `answer_key.json`, which gives the accepted answers to its answerable questions:

```json
{"q1": ["Liv Ullmann", "Ullmann"]}
```

Each key is the id of a question with `answerable: true`; each value is a non-empty list of texts with at least one word. `check`, `run` and `rescore` refuse a malformed file and name it. The `questions` score then counts an answerable question as right only when its answer contains one of the accepted answers (word by word, ignoring case); a question without a key counts as right when answered, and is listed as `unchecked`. The file is kept out of the case's `input_sha256`, so you can correct a key and `rescore` the kept outputs without running the program again. Details are in [docs/scorers.md](scorers.md).

## Held-out cases

A program tuned against a set of cases does well on those cases whether or not it got better. Held-out cases test it on cases it was never tuned against. Mark a case with `"held_out": true` in its `case.json`; every other case is an everyday case.

```bash
ai-output-evals run cases/ --cmd "my-program {case} {out}" --out run.json                  # while tuning: everyday cases
ai-output-evals run cases/ --cmd "my-program {case} {out}" --held-out --out held-out.json  # before a release
```

A run covers one set. It exits 2 when the chosen set has no cases. The `inspect` command takes the same choice as `-T held_out=true`.

Tune on the everyday cases only. Each set has its own baseline: make the held-out one with `baseline` from a held-out run, and give it its own outputs file if you keep outputs. Before a release, run `--held-out` and compare it with that baseline:

```bash
ai-output-evals baseline held-out.json -o baseline-held-out.json   # once, then after each intended change
ai-output-evals compare held-out.json baseline-held-out.json       # before a release
```

`compare` refuses a run and a baseline of different sets. To move a case, edit its `held_out`, then rebuild each set's baseline the next time you run that set: one drops the case and the other gains it. Until then, `compare` reports a case that left as `MOVED` rather than `MISSING`, which does not fail the comparison, and `rescore` leaves its kept outputs out with a warning, refusing when every kept output has moved. The reasons are in [docs/decisions/005-held-out-cases.md](decisions/005-held-out-cases.md).

Moves go one way in practice. A held-out case whose failures you have studied is spent: move it to the everyday set and write a fresh case to replace it. An everyday case has been tuned against, so it cannot become held out honestly.

Leave the field out of everyday cases. Writing `"held_out": false` into an existing case changes the hash of its `case.json`, and its kept outputs no longer rescore.

## Example set

`examples/bergman` holds six cases: three films by Ingmar Bergman, each in English and Swedish, with a reference note and variants with planted errors. It is the self-test and a small public benchmark; see [docs/examples.md](examples.md).
