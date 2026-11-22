# Roadmap

## Active

- [x] Hook a first program into `ai-output-evals run` and commit synthetic cases for it.
- [x] `unsupported` counts a program's fixed section headings (such as "Executive Summary") as names the sources lack, which also lowers `grounding`. Let a suite or case list template words to ignore, or skip headings.
- [x] A concurrency limit for free runs, so programs that load a large local model can run one case at a time without a wrapper script that calls `ai-output-evals run` once per case.

## Icebox

- [ ] Word error rate scorer through the optional `jiwer` extra.
- [ ] Scorers for term selection (precision and recall) and for the stability of a term list across repeats.
- [ ] Verifier precision, recall and F1 against human-labelled errors.
- [ ] Retention of a note's content between two versions of a program.
- [ ] Fragment-level extractive coverage and density (Grusky et al., 2018) as a grounding companion.
- [ ] Validation of the scorers against human judgement, mostly English.
- [ ] Public release: visibility, `CONTRIBUTING.md` with a CI prose check (move README's Development and House style sections into it), `CITATION.cff`, citable archive.
- [ ] Replay of paid calls for any language, for example through a recording proxy.
- [ ] A language check that flags a note written in a different language than its case.
