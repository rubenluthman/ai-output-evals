# Roadmap

## Active

- Find why `test_paid_run_with_exact_phrase_passes_only_that_key_and_stops_at_cap` failed once in a full test run that took five times its usual time. The assertion text was not kept, and the test passed in 20 runs alone and in every later full run. Paid runs are serial, so the cost cap has no known timing path; keep the failure output the next time it fails.

## Icebox

- Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- Verifier precision, recall and F1 against human-labelled errors.
- Retention of a note's content between two versions of a program.
- Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- Validation of the scorers against human judgement, mostly English.
