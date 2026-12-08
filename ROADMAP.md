# Roadmap

## Active

- Make the `questions` score check the answer text. Today it checks only whether each question was answered or left open, so a program that gives wrong answers still scores: a small local model that answered none of the answerable questions correctly and left none of the unanswerable ones open scored 0.5 in every case. A case records no expected answer today (`reference_answers` is read only by the replay program), so the case format needs one, or the answer must be checked against the sources.

## Icebox

- Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- Verifier precision, recall and F1 against human-labelled errors.
- Retention of a note's content between two versions of a program.
- Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- Validation of the scorers against human judgement, mostly English.
