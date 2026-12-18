# AI output evals

Checks the output of programs that use AI. It runs any command-line program over a folder of saved examples, scores what comes out, and compares the run with a committed baseline.

It is an extension for [Inspect AI](https://inspect.aisi.org.uk/) (MIT license, UK AI Security Institute), which does the running, repeating and logging. The scorers are plain Python with no dependencies and work without Inspect. Nothing here calls a model, so a run costs nothing unless you opt in to a paid provider.

## Problems it solves

| Problem | What it gives |
| :--- | :--- |
| Scoring AI output needs labels or a second model, which cost time or money and drift. | Nine deterministic scorers for English and Swedish that need neither: [docs/scorers.md](docs/scorers.md) |
| Evaluation tools expect a model API, not your own program. | A task that runs any command, with `{case}` and `{out}` placeholders: [docs/running.md](docs/running.md#program-contract) |
| A program under test spends money with whatever API key is set. | A money guard: no keys unless you pass one provider's key on purpose, with a cost cap: [docs/running.md](docs/running.md#money-guard) |
| Repeats of the same run differ, so every change looks like a change. | `compare` marks the scores that got worse over all cases, with a shuffle test that allows for noise between repeats: [docs/running.md](docs/running.md#output) |
| A program tuned against its test cases scores well whether or not it got better. | A held-out set that runs only before a release: [docs/cases.md](docs/cases.md#held-out-cases) |
| A scorer changes over a long series of runs, and old and new scores stop being comparable. | Kept outputs that `rescore` scores again in seconds, without running the program: [docs/running.md](docs/running.md#comparing-over-time) |
| A model that picks one answer with a confidence needs its own throwaway scoring script. | `picks` reports the share right by confidence cutoff, calibration, what a limited review would find and whether the order of the options changes the pick: [docs/picks.md](docs/picks.md) |
| A layered review of AI output has no record anyone can recount, and the person deciding is swayed by what a layer thought. | An append-only record file with a checker, seeded audit draws and a blind question page: [docs/reviews.md](docs/reviews.md) |
| A test suite's failures go nowhere a review report can count, and a planted defect can ship. | A pytest plugin that writes a suite's failures as review records, and a seed guard that refuses a commit or release holding planted content: [docs/reviews.md](docs/reviews.md) |
| Nobody knows later which model, prompt or input gave a score. | Provenance on every row: program commit, model, prompt hash, seed, temperature, token counts and the SHA-256 of each input |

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
uv run ai-output-evals run examples/bergman --cmd "python -m ai_output_evals.replay {case} {out}" --out clean.json --repeats 2
uv run ai-output-evals baseline clean.json -o baseline.json
uv run ai-output-evals run examples/bergman --cmd "python -m ai_output_evals.replay {case} {out} --variant wrong_year" --out run.json --repeats 2
uv run ai-output-evals compare run.json baseline.json     # exit code 1: scores got worse
```

Score one saved output without Inspect (the bundled cases set `reference_transcript`, so without the runner extra they need `[speech]`):

```bash
uv run ai-output-evals score examples/bergman/persona-en output.json --details
```

To write your own cases, see [docs/cases.md](docs/cases.md); to connect your program, [docs/running.md](docs/running.md).

## License

MIT. See [LICENSE](LICENSE).
