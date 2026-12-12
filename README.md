# AI output evals

The package checks the output of programs that use AI: it runs any command-line program over a folder of saved examples, scores what comes out, and compares a run with a committed baseline.

It is an extension for [Inspect AI](https://inspect.aisi.org.uk/) (MIT license, UK AI Security Institute), which does the running, repeating and logging. The scorers are plain Python with no dependencies and work without Inspect. Nothing here calls a model, so a run costs nothing unless you opt in to a paid provider (see [Money guard](#money-guard)).

What it adds to Inspect:

- Scorers that need no labels and no model, deterministic, for English and Swedish: [docs/scorers.md](docs/scorers.md).
- A task that runs any program on a case folder, with `{case}` and `{out}` placeholders.
- A money guard: programs run without API keys unless you pass one provider's key on purpose, with a cost cap.
- A baseline diff: `ai-output-evals compare` marks the cases that got worse and ignores noise between repeats.
- Provenance on every row: program commit, model, prompt hash, seed, temperature, token counts and the SHA-256 of each input.

## Install

Requires Python 3.13 or newer. With [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/rubenluthman/ai-output-evals && cd ai-output-evals
uv sync                      # installs Inspect AI and the test tools from the lock file
uv run pytest                # runs the tests
```

The scorers alone need nothing: `pip install ai-output-evals`. The runner needs the extra `pip install 'ai-output-evals[inspect]'`, which also brings `jiwer` for the `wer` scorer. With the scorers alone, `wer` needs `pip install 'ai-output-evals[speech]'`.

## Quick start

Run the bundled example set, with a program that replays a recorded output with one planted error, and write a baseline from the clean run:

```bash
uv run ai-output-evals run examples/bergman --cmd "python -m ai_output_evals.replay {case} {out}" --out clean.json
uv run ai-output-evals baseline clean.json -o baseline.json
uv run ai-output-evals run examples/bergman --cmd "python -m ai_output_evals.replay {case} {out} --variant wrong_year" --out run.json
uv run ai-output-evals compare run.json baseline.json     # exit code 1: cases got worse
```

Score one saved output without Inspect (the bundled cases set `reference_transcript`, so without the runner extra they need `[speech]`):

```bash
uv run ai-output-evals score examples/bergman/persona-en output.json --details
```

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
| `fixed_lines` | Optional list of lines the program writes in every note, such as its section headings. `grounding` and `unsupported` skip a note line that equals a listed line, ignoring heading marks, list markers, surrounding spaces and case. Only whole lines match. |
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

Each key is the id of a question with `answerable: true`; each value is a non-empty list of texts with at least one word. `check`, `run` and `rescore` refuse a malformed file and name it. The `questions` score then counts an answerable question as right only when its answer contains one of the accepted answers (word by word, ignoring case); a question without a key counts as right when answered, and is listed as `unchecked`. The file is kept out of the case's `input_sha256`, so you can correct a key and `rescore` the kept outputs without running the program again. Details are in [docs/scorers.md](docs/scorers.md).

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

`compare` refuses a run and a baseline of different sets. To move a case, edit its `held_out`, then rebuild each set's baseline the next time you run that set: one drops the case and the other gains it. Until then, `compare` reports a case that left as `MOVED` rather than `MISSING`, which does not fail the comparison, and `rescore` leaves its kept outputs out with a warning, refusing when every kept output has moved. The reasons are in [docs/adr/0005-held-out-cases.md](docs/adr/0005-held-out-cases.md).

Moves go one way in practice. A held-out case whose failures you have studied is spent: move it to the everyday set and write a fresh case to replace it. An everyday case has been tuned against, so it cannot become held out honestly.

Leave the field out of everyday cases. Writing `"held_out": false` into an existing case changes the hash of its `case.json`, and its kept outputs no longer rescore.

## Program contract

The program is any command. `{case}` becomes the case folder and `{out}` an empty output folder. The program must write `{out}/output.json`:

```json
{
  "note": "# Title\n\n- A point. [slide 2]\n",
  "transcript": "Plain text from a speech engine.",
  "answers": [
    {"id": "q1", "answer": "Bibi Andersson plays Alma."},
    {"id": "q2", "answer": "", "open": true}
  ],
  "meta": {
    "git_commit": "abc1234",
    "model": "model-id",
    "prompt_hash": "sha256 of the prompt template",
    "seed": 7,
    "temperature": 0.2,
    "input_tokens": 1800,
    "output_tokens": 420
  }
}
```

`note` is Markdown. `transcript` is plain text, for a speech engine; it is optional, and a missing one scores 1.0 on `wer` when the case has a reference transcript. Citations look like `[slide 3]`, `[slides 2-4]`, `[bild 2]` or `[p. 5]`. An answer counts as answered when its text is not empty and `open` is not true. Every `meta` key is optional; what the program reports is stored on each row, and the token counts feed the money guard. The program exits with status 0; any other status is recorded as an error for that row. The program must not read `answer_key.json`.

## Output

`ai-output-evals run` writes `run.json`: one row per case, condition and repeat, with `scores`, `versions`, `details` (what each scorer found, for reading), `provenance`, `error` and `output` (the program's `note`, `answers` and `transcript`; a run file from before 0.4.2 has no `output`, and still makes a baseline and compares). Inspect's own log goes to `logs/`, or to the folder `--log-dir` names; with `pandas` installed, Inspect's `samples_df` reads it too. Use `--repeats N` for repeats and `--condition NAME` to label a setup so several setups share one file.

A program that cannot start (not found, not executable) gives each of its rows the error `cannot start '<program>': <reason>`. If anything else stops the run part way, every case and repeat that never ran still gets a row, with the error `not run: the run stopped after an error`, and `run` prints `run stopped early: <reason>`. `run` exits 1 when any row has an error, so `baseline` leaves those rows out with a warning. `baseline` refuses a run where every row has an error and exits 2, leaving any earlier baseline in place, because an empty baseline would pass every later run.

The run file also says which set it holds (`held_out`) and lists the ids of the cases left out because they are in the other set (`left_out`); see [Held-out cases](#held-out-cases).

`ai-output-evals baseline` also keeps each case's program `prompt_hash` values (`prompt_hashes`, empty when the program reports none). When `compare` finds a worse or better score whose prompt hashes differ from the baseline's, it keeps the status, so a worse score still exits 1, and ends the line with `prompt changed since the baseline`. The summary then counts those scores and says to rebuild the baseline if the prompt change was intended. A baseline without hashes, or a program that reports none, gives no mark.

A changed case gets the same treatment. Each run row carries `answer_key_sha256` (null without an answer key), and `baseline` keeps a fingerprint of each case's file hashes and key hash (`case_hashes`). When `compare` finds a worse or better score whose fingerprint differs from the baseline's, it keeps the status and ends the line with `case changed since the baseline`; the summary counts those scores and says to rebuild the baseline, or rescore the kept outputs, if the case change was intended. A baseline without `case_hashes` gives no mark. The reason is in [docs/adr/0006-answer-key-and-case-hashes.md](docs/adr/0006-answer-key-and-case-hashes.md).

Use `--parallel N` to run at most N programs at once, repeats included. `--parallel 1` runs them strictly one after another, which a program that loads a large local model needs. N must be 1 or more. Without the option, Inspect decides how many run at once. A paid run always goes one at a time, so `--paid` with `--parallel` above 1 is refused.

Each program may run for 300 seconds; `--timeout SECONDS` changes the limit. A program still running at the limit is stopped, and its row gets the error `exit -1: timed out`.

`compare` calls a score worse or better only when its mean moved by more than both `--tolerance` (default 0) and twice the larger standard deviation of the repeats in the run or the baseline, so repeat noise does not count as change. A smaller move is `same`.

## Comparing over time

A score is comparable with another only when both came from the same scorer version, so every comparison within one study should use one release of this package. Record the release (`scorer_versions` in the run file) with the study.

A scorer will change during a long study. To keep the old and new scores comparable, keep the outputs and score them again, instead of running the program again and getting new outputs:

```bash
ai-output-evals baseline run.json -o baseline.json --keep-outputs baseline-outputs.json
# later, with a newer release installed:
ai-output-evals rescore baseline-outputs.json --cases cases/ --out run.json --baseline baseline.json
ai-output-evals baseline run.json -o baseline.json --keep-outputs baseline-outputs.json
```

`--keep-outputs` is opt-in: a baseline of real recordings must never pick up private outputs by default. It writes a second file (schema `ai-output-evals-outputs-1`) with each row's output and provenance, and the baseline records that file's name and SHA-256 under `outputs`. `rescore` scores each output with the installed scorers and writes an ordinary run file, marking each row with the release that rescored it (`rescored_with`); it takes seconds, runs no program and reads no key. It refuses an entry whose case files no longer match the `input_sha256` in its provenance, and, with `--baseline`, an outputs file whose hash differs from the one the baseline records. At the end of a study, rescore all kept outputs with any one release, so every score in the study comes from the same scorers. The reason is in [docs/adr/0002-kept-outputs.md](docs/adr/0002-kept-outputs.md).

## Scorers

Nine scores, each with a name and a version recorded on every row: `terms`, `grounding`, `unsupported`, `language`, `wer`, `questions`, `citations`, `structure_f1`, `structure_error`. Formulas, limits and the prior work each follows are in [docs/scorers.md](docs/scorers.md). The version changes whenever a definition changes, and `ai-output-evals compare` refuses to compare different versions.

## Money guard

By default every API-key-like environment variable (`*_API_KEY`, `*_TOKEN`, `*SECRET*`, `*PASSWORD*`, provider prefixes such as `ANTHROPIC_` and `OPENAI_`, and similar) is removed before the program starts. A paid run is opt-in:

```bash
ai-output-evals run cases/ --cmd "my-program {case} {out}" --paid anthropic --model claude-sonnet-5-5 --max-cost 2.00
```

It prints a rough estimate from a dated price table (`ai-output-evals prices`), asks you to type a confirmation phrase at a terminal, passes that one provider's key and nothing else, runs one case at a time, and stops starting programs once spend reported through `meta` token counts reaches the cap. A program that reports no token counts is charged the full estimate for each run. The estimate assumes 4,000 output tokens per run; set `--est-output-tokens N` to what your program writes. The cap is checked before each run, counting runs in progress, so only a single run's own cost beyond its estimate can overshoot it. The reason for this design is in [docs/adr/0001-money-guard.md](docs/adr/0001-money-guard.md).

## Using the `inspect` command

Installing the package registers `ai_output_evals/eval_cases` and the `output_evals` scorer with Inspect. The program runs in a scrubbed environment, so give its full path if it is not on `PATH`:

```bash
inspect eval ai_output_evals/eval_cases -T cases=examples/bergman -T cmd="/path/to/python -m ai_output_evals.replay {case} {out}" --model mockllm/model
```

The command works the same in an editable install (`uv sync`). The model is never called; `mockllm/model` only satisfies Inspect.

## Example set

`examples/bergman` holds six cases: three films by Ingmar Bergman, each in English and Swedish, with a reference note and variants with planted errors. It is the self-test and a small public benchmark; see [docs/examples.md](docs/examples.md).

## Checking cases and releases without a run

`ai-output-evals check <cases>` loads and validates every case folder with the installed version and runs nothing: no program, no model, no key, no cost. It prints one line per case, marks the held-out ones and counts them, lists any id that more than one folder holds (`duplicate <id>: <folders>`), and exits 0 when all are valid, 1 when any is invalid (naming the case and why) or an id is used twice, 2 when it cannot run (no such folder, no cases, unreadable files). Use it to see whether your cases still load after an update.

`scripts/consumers-gate --to <tag> --pins <file> --baseline <path>` is the gate for the shared commit-checks `roll-out`. For each consumer in the pins report (`commit-checks pins --json`) that loads this package, it compares the `scorer_versions` in the consumer's baseline (`<consumer path>/<path>`) with the scorers defined at `<tag>`, read with `git show`. It prints `{"<consumer>": {"decision": "go" | "hold", "reason": "..."}}`. A consumer is held when a scorer version changed, a scorer the baseline records was removed, or the baseline can't be read. A scorer that is new in the release holds no one: `compare` checks only the scorers the baseline names and lists new scores as new. The reason says "rescore the kept outputs" when the baseline names an outputs file (see "Comparing over time"), and "rebuild the baseline" otherwise. It exits 1 and holds everyone when the tag or the pins file can't be read.

## Development

```bash
./scripts/verify_commit.sh     # tests (skipped when only docs changed) and the shared commit checks; needs uv, vale and gitleaks
scripts/install-hooks.sh       # once after cloning: turns on the tracked hooks
```

See [AGENTS.md](AGENTS.md) for the rules every change follows and [ARCHITECTURE.md](ARCHITECTURE.md) for how the parts fit.

## House style

<!-- house-style-paragraph:start -->
This project follows a shared house style for wording, punctuation, and headings. It asks for concrete properties instead of claims of quality, and for facts instead of filler. Parenthetical breaks require a spaced en dash ( – ) instead of an em dash, following Swedish and British typographic standards. Headings use sentence case, as in American technical style guides. [Vale](https://vale.sh) enforces these checks via the [house-style](https://github.com/rubenluthman/house-style) package, and each rule's message gives its reason.
<!-- house-style-paragraph:end -->

## License

MIT. See [LICENSE](LICENSE).
