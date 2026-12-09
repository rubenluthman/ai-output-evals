# Roadmap

## Active

- Find why `test_paid_run_with_exact_phrase_passes_only_that_key_and_stops_at_cap` (`tests/test_run_end_to_end.py`) failed once. The test runs six cases under a $0.01 cap and expects one finished row, five `cost cap reached` rows and exit code 1. It failed in one full test run on a loaded machine, taking 61 s against its usual 12 s; the assertion text was not kept. It then passed in 20 runs alone and in three full runs at load 7 – 11. Ruled out so far: paid runs are serial (`max_samples: 1`), so the cap has no known timing path, and the program timeout (300 s) is far above 61 s. Its first assertion shows only the two row counts, not the rows' errors, so a failure there does not say which error a row got.
- `terms` counts a Swedish one-word term of four or more characters as correct when it sits inside a longer word, digits included: the term *1000* is found in *10000*, so a wrong number is reported as spelled right. `questions` refuses the same match for a key with digits (the `letters_only` flag of `_contains_phrase` in `scorers.py`); `terms` calls it without the flag, and `docs/scorers.md` describes the match as intended. Changing it changes the `terms` definition, so its version changes (ADR-0004) and consumers rescore their kept outputs.

## Icebox

- Term selection: precision and recall of the terms a program picks out against the case's `terms`. Needs an output field for the picked list; an added optional field keeps the outputs schema name (ADR-0003).
- Term-list stability: how much a program's picked term list differs between repeats of one case. Needs the same output field. It reads several outputs of one case, so it is a run-level measure, not a scorer, which reads one output.
- Verifier precision, recall and F1: for a program that flags its own likely errors, compare its flags with errors a person marked in the case. Needs an output field for the flags and a case field for the marked errors, so unlike the other scorers its cases need human labels.
- Retention: how much of an earlier program version's note a later version keeps. It compares the kept outputs of two runs (run files keep `output` since 0.4.2), not an output with its case, so it belongs beside `compare`, not among the scorers.
- Fragment-level extractive coverage and density (Grusky et al., *Newsroom*, NAACL 2018) beside `grounding`, which checks word sets only; `docs/scorers.md` names this as a limit of `grounding`. Needs only the sources and the note.
- Validation of the scorers against human ratings of the same outputs. Published human-rated sets are mostly English, so the Swedish rules (containment matching, Swedish stopwords) need ratings made for this project.
