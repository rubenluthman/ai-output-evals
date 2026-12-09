# Roadmap

## Active

- A curly apostrophe (’) and a straight one (') make different words, so the same word written two ways does not match. The shared word rule (`text.words`) keeps both inside a word but never folds one into the other, and every scorer that compares words inherits that. Seen: sources *Eugene O'Neill wrote it.* and note *Eugene O’Neill wrote it.* give `grounding` 0.0 and `unsupported` 1.0; the key *O'Neill* fails against the answer *O’Neill*; the term *O'Neill* is missing from a note that writes *O’Neill*. Models and word processors often write the curly form while pasted or typed sources hold the straight one, or the other way round. Folding ’ into ' changes the definition of every scorer that reads words, so each one whose result can change gets a new version (ADR-0004); `terms` and `questions` keep the versions 0.4.6 gives them if the fold ships before that release.

## Waiting

- Waits for `test_paid_run_with_exact_phrase_passes_only_that_key_and_stops_at_cap` (`tests/test_run_end_to_end.py`) to fail again, because its one failure left no cause behind and the cause cannot be found without one. The test runs six cases under a $0.01 cap and expects one finished row, five `cost cap reached` rows and exit code 1. It failed once in a full test run on a loaded machine, taking 61 s against its usual 12 s, and then passed in 20 runs alone and in three full runs at load 7 – 11. Ruled out: paid runs are serial (`max_samples: 1`), so the cap has no known timing path; the program timeout (300 s) is far above 61 s; and Inspect 0.3.291 writes every buffered sample before it returns the log, whose samples it reads back from that file. Each assertion now shows every row's case, error and note, the exit code and the end of stderr, so the next failure names its cause. A weekly watch searches the test runs of this repository for that failure; when it reports one, this item moves to Active.

## Icebox

- Picked terms: an output field for the terms a program picks out of the sources (an added optional field keeps the outputs schema name, ADR-0003), and two measures on it. Term selection: precision and recall of the picked list against the case's `terms`, a scorer. Term-list stability: how much the picked list differs between repeats of one case; it reads several outputs of one case, so it is a run-level measure, not a scorer, which reads one output.
- Verifier precision, recall and F1: for a program that flags its own likely errors, compare its flags with errors a person marked in the case. Needs an output field for the flags and a case field for the marked errors, so unlike the other scorers its cases need human labels.
- Retention: how much of an earlier program version's note a later version keeps. It compares the kept outputs of two runs (run files keep `output` since 0.4.2), not an output with its case, so it belongs beside `compare`, not among the scorers.
- Fragment-level extractive coverage and density (Grusky et al., *Newsroom*, NAACL 2018) beside `grounding`, which checks word sets only; `docs/scorers.md` names this as a limit of `grounding`. Needs only the sources and the note.
- Validation of the scorers against human ratings of the same outputs. Published human-rated sets are mostly English, so the Swedish rules (containment matching, Swedish stopwords) need ratings made for this project.
