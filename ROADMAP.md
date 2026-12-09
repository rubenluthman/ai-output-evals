# Roadmap

## Active

- `fixed_lines` treats a curly and a straight apostrophe as different, so a listed line with ' does not drop the same note line written with ’ (`text.drop_fixed_lines` compares whole lines through `_line_key`, not through `words`). Steps: a case lists the heading *The film's themes* and a model writes *The film’s themes* in a note; `grounding` then judges the heading as a sentence and can mark it ungrounded. The fix changes `grounding` and `unsupported` again (version 4). If it ships before consumers adopt 0.4.6, they still rescore only once.

## Waiting

- Waits for `test_paid_run_with_exact_phrase_passes_only_that_key_and_stops_at_cap` (`tests/test_run_end_to_end.py`) to fail again, because its one failure left no cause behind and the cause cannot be found without one. The test runs six cases under a $0.01 cap and expects one finished row, five `cost cap reached` rows and exit code 1. It failed once in a full test run on a loaded machine, taking 61 s against its usual 12 s, and then passed in 20 runs alone and in three full runs at load 7 – 11. Ruled out: paid runs are serial (`max_samples: 1`), so the cap has no known timing path; the program timeout (300 s) is far above 61 s; and Inspect 0.3.291 writes every buffered sample before it returns the log, whose samples it reads back from that file. Each assertion now shows every row's case, error and note, the exit code and the end of stderr, so the next failure names its cause. A weekly watch searches the test runs of this repository for that failure; when it reports one, this item moves to Active.

## Icebox

- Picked terms: an output field for the terms a program picks out of the sources (an added optional field keeps the outputs schema name, ADR-0003), and two measures on it. Term selection: precision and recall of the picked list against the case's `terms`, a scorer. Term-list stability: how much the picked list differs between repeats of one case; it reads several outputs of one case, so it is a run-level measure, not a scorer, which reads one output.
- Verifier precision, recall and F1: for a program that flags its own likely errors, compare its flags with errors a person marked in the case. Needs an output field for the flags and a case field for the marked errors, so unlike the other scorers its cases need human labels.
- Retention: how much of an earlier program version's note a later version keeps. It compares the kept outputs of two runs (run files keep `output` since 0.4.2), not an output with its case, so it belongs beside `compare`, not among the scorers.
- Fragment-level extractive coverage and density (Grusky et al., *Newsroom*, NAACL 2018) beside `grounding`, which checks word sets only; `docs/scorers.md` names this as a limit of `grounding`. Needs only the sources and the note.
- Validation of the scorers against human ratings of the same outputs. Published human-rated sets are mostly English, so the Swedish rules (containment matching, Swedish stopwords) need ratings made for this project.
