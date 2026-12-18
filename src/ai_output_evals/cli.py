"""Command line: ``ai-output-evals run | check | score | baseline | rescore | compare | picks | reviews | prices``."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__, guard
from . import outputs as kept
from . import picks, reviews
from .compare import CompareError, compare, error_rows, load_json, make_baseline
from .providers import PRICE_TABLE_DATE, providers
from .runner import case_paths, duplicate_ids, load_case, set_name
from .scorers import Output, round6, score_all


def _cmd_run(a: argparse.Namespace) -> int:
    try:
        from inspect_ai import eval as inspect_eval

        from .export import rows_from_log, write_run
        from .inspect_ext import eval_cases
    except ImportError:
        print("ai-output-evals run needs Inspect AI: pip install 'ai-output-evals[inspect]'", file=sys.stderr)
        return 2
    if a.parallel is not None and a.parallel < 1:
        print("refused: --parallel must be 1 or more", file=sys.stderr)
        return 3
    if a.paid and a.parallel is not None and a.parallel > 1:
        print("refused: a paid run goes one case at a time; drop --parallel or set it to 1", file=sys.stderr)
        return 3
    provider = a.paid or a.provider
    if a.paid:
        try:
            kind = guard.get_provider(a.paid).kind
        except KeyError as e:
            print(f"refused: {e.args[0]}", file=sys.stderr)
            return 3
        if kind != "paid":
            print(f"refused: provider {a.paid!r} is {kind}, not paid; drop --paid", file=sys.stderr)
            return 3
    try:
        task = eval_cases(
            cases=a.cases,
            cmd=a.cmd,
            condition=a.condition,
            provider=provider,
            model=a.model or "",
            max_cost=a.max_cost or 0.0,
            est_output_tokens=a.est_output_tokens,
            timeout=a.timeout,
            epochs=a.repeats,
            held_out=a.held_out,
        )
    except guard.GuardError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 3
    except (ValueError, TypeError, AttributeError, OSError) as e:
        # The same load errors `check` reports; a case that will not load means nothing can run.
        print(f"cannot run: {e}", file=sys.stderr)
        return 2
    if a.paid is None and provider != "local" and provider != "replay":
        print("refused: a paid provider needs --paid", file=sys.stderr)
        return 3
    # A paid run goes one case at a time, so the cap is checked before every program start.
    # Inspect counts every repeat (epoch) as a sample, so max_samples caps programs running at once.
    limits = {"max_samples": 1, "max_tasks": 1} if a.paid else {}
    if a.parallel is not None:
        limits = {"max_samples": a.parallel, "max_tasks": 1}
    logs = inspect_eval(task, model="mockllm/model", log_dir=a.log_dir, display="none", **limits)
    rows = [r for log in logs for r in rows_from_log(log)]
    # Inspect stops a run at the first sample that raises; its rows say so, and so does the exit code.
    stopped = [log for log in logs if log.status != "success"]
    for log in stopped:
        print(f"run stopped early: {log.error.message if log.error else log.status}", file=sys.stderr)
    left_out = task.metadata["ai_output_evals_left_out"]
    run = write_run(rows, a.out, a.held_out, left_out)
    failed = [r for r in run["rows"] if r["error"]]
    note = ""
    if left_out and not a.held_out:
        note = f"; {len(left_out)} held-out case{'' if len(left_out) == 1 else 's'} left out"
    print(f"{len(run['rows'])} rows written to {a.out}; {len(failed)} with errors{note}")
    for r in failed[:5]:
        print(f"  {r['case']} repeat {r['repeat']}: {r['error']}", file=sys.stderr)
    return 1 if failed or stopped else 0


def _cmd_score(a: argparse.Namespace) -> int:
    try:
        folder = load_case(a.case)
        raw = json.loads(Path(a.output).read_text(encoding="utf-8"))
    except (ValueError, TypeError, AttributeError, OSError) as e:
        print(f"cannot score: {e}", file=sys.stderr)
        return 2
    out = Output(raw.get("note") or "", list(raw.get("answers") or []), str(raw.get("transcript") or ""))
    results = score_all(folder.case, out)
    for n, r in results.items():
        v = "skipped" if r.value is None else f"{round6(r.value):g}"
        print(f"{n} (v{r.version}): {v}")
        if a.details:
            print("   ", json.dumps(r.details, ensure_ascii=False))
    return 0


def _cmd_baseline(a: argparse.Namespace) -> int:
    try:
        run = load_json(a.run)
        saved = kept.dump(kept.make_outputs(run)) if a.keep_outputs else None
        ref = {"file": Path(a.keep_outputs).name, "sha256": kept.sha256_bytes(saved)} if saved else None
        base = make_baseline(run, ref)
    except CompareError as e:
        print(e, file=sys.stderr)
        return 2
    for e in error_rows(run["rows"]):
        print(f"warning: {e['case']} repeat {e['repeat']} failed and is left out: {e['error']}", file=sys.stderr)
    if saved:
        Path(a.keep_outputs).write_bytes(saved)
        print(f"outputs of {len(json.loads(saved)['entries'])} rows written to {a.keep_outputs}")
    Path(a.output).write_text(json.dumps(base, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"baseline with {len(base['entries'])} entries written to {a.output}")
    return 0


def _cmd_rescore(a: argparse.Namespace) -> int:
    try:
        data, digest = kept.load_outputs(a.outputs)
        base = load_json(a.baseline) if a.baseline else None
        rows, left_out = kept.rescore(data, digest, a.cases, base)
    except (CompareError, ValueError, TypeError, AttributeError, OSError) as e:
        print(f"cannot rescore: {e}", file=sys.stderr)
        return 2
    from .export import write_run

    held_out = bool(data.get("held_out"))
    if not rows:
        # An empty run would make an empty baseline, which every later run passes.
        why = (f"every kept output is in the {set_name(not held_out)} set now; run that set and rebuild its baseline"
               if left_out else "the outputs file holds no outputs")
        print(f"cannot rescore: {why}", file=sys.stderr)
        return 2
    for case in left_out:
        print(f"warning: {case} is in the {set_name(not held_out)} set now; its kept outputs are left out", file=sys.stderr)
    write_run(rows, a.out, held_out, left_out)
    print(f"{len(rows)} rows rescored and written to {a.out}")
    return 0


def _cmd_compare(a: argparse.Namespace) -> int:
    try:
        report = compare(load_json(a.run), load_json(a.baseline), a.tolerance)
    except CompareError as e:
        print(f"cannot compare: {e}", file=sys.stderr)
        return 2
    print(report.text())
    return 0 if report.ok else 1


def _named(option: str, text: str) -> tuple[str, str]:
    name, sep, value = text.partition("=")
    if not (name and sep and value):
        raise picks.PicksError(f"{option} {text}: expected NAME=VALUE")
    return name, value


def _pair(option: str, text: str) -> tuple[str, str]:
    parts = text.split(",")
    if len(parts) != 2 or not all(parts):
        raise picks.PicksError(f"{option} {text}: expected two variants as v1,v2")
    return parts[0], parts[1]


def _cmd_picks(a: argparse.Namespace) -> int:
    try:
        try:
            cutoffs = tuple(float(c) for c in a.cutoffs.split(","))
        except ValueError as e:
            raise picks.PicksError(f"--cutoffs {a.cutoffs}: expected numbers separated by commas") from e
        if a.budget is not None and a.budget < 0:
            raise picks.PicksError("--budget must be 0 or more")
        accept = {label: opts.split(",") for label, opts in (_named("--accept", t) for t in a.accept)}
        data = picks.load(a.picks, a.labels, accept)
        for text in a.average:
            name, both = _named("--average", text)
            picks.average(data, name, *_pair("--average", both))
        rules = [(name, picks.read_ids(path)) for name, path in (_named("--rule", t) for t in a.rule)]
        order_pairs = [_pair("--order-pair", t) for t in a.order_pair]
        text = picks.report(data, a.default, cutoffs, rules, a.budget, a.tally, order_pairs)
    except picks.PicksError as e:
        print(f"cannot score picks: {e}", file=sys.stderr)
        return 2
    n = len(data.unpicked)
    if n:
        rows = "row has no pick and is" if n == 1 else "rows have no pick and are"
        print(f"warning: {n} labeled {rows} left out", file=sys.stderr)
    print(text, end="")
    return 0


def _cmd_check(a: argparse.Namespace) -> int:
    root = Path(a.cases)
    if not root.is_dir():
        print(f"cannot check: {a.cases} is not a folder", file=sys.stderr)
        return 2
    try:
        paths = case_paths(root)
    except OSError as e:
        print(f"cannot check: {e}", file=sys.stderr)
        return 2
    if not paths:
        print(f"cannot check: no case.json under {a.cases}", file=sys.stderr)
        return 2
    bad = held = 0
    loaded = []
    for p in paths:
        try:
            folder = load_case(p)
        except (ValueError, TypeError, AttributeError) as e:
            bad += 1
            print(f"invalid  {p}: {e}")
        except OSError as e:
            print(f"cannot check: {e}", file=sys.stderr)
            return 2
        else:
            loaded.append(folder)
            held += folder.held_out
            print(f"ok       {folder.id}{' (held out)' if folder.held_out else ''}")
    # One id in two folders, often a copied folder marked held out, makes run and rescore refuse the set.
    dups = duplicate_ids(loaded)
    for case_id, folders in dups.items():
        print(f"duplicate {case_id}: {', '.join(str(f) for f in folders)}")
    summary = f"{len(paths) - bad} of {len(paths)} cases valid{f'; {held} held out' if held else ''}"
    if dups:
        summary += f"; {len(dups)} id{'' if len(dups) == 1 else 's'} used by more than one folder"
    print(summary)
    return 1 if bad or dups else 0


def _cmd_reviews(a: argparse.Namespace) -> int:
    try:
        return _REVIEWS[a.reviews_command](a)
    except (reviews.ReviewsError, OSError, ValueError) as e:
        print(f"cannot run reviews {a.reviews_command}: {e}", file=sys.stderr)
        return 2


def _reviews_check(a: argparse.Namespace) -> int:
    rep = reviews.check(a.folder, a.root, a.repo, a.branch, a.since, a.paths)
    for line in rep.notes:
        print(f"note: {line}")
    for line in rep.problems:
        print(f"problem: {line}")
    if a.first_seen:
        st = reviews.load_state(a.folder)
        for fid, wave in reviews.first_seen_waves(st).items():
            print(f"first seen: {fid} {wave}")
    print(f"{rep.records} records read; {len(rep.problems)} problem{'' if len(rep.problems) == 1 else 's'}")
    return 1 if rep.problems else 0


def _reviews_sample(a: argparse.Namespace) -> int:
    strata = load_json(a.strata) if a.strata else None
    written = reviews.sample(a.folder, a.subject, a.of, a.rate, a.min, a.seed, a.round, strata, a.seeds, a.root, a.include_reconstructed)
    for r in written:
        print(f"{r['id']}: drew {len(r['drawn'])} of {len(r['population'])} {a.of}{' in ' + r['stratum'] if 'stratum' in r else ''}")
    if not written:
        print(f"nothing to sample: no {a.of} items")
    return 0


def _reviews_questions(a: argparse.Namespace) -> int:
    now = datetime.fromisoformat(a.now) if a.now else None
    text, batch = reviews.questions(a.folder, a.subject, a.round, a.seed, a.seeds, a.repeat_rate, a.repeat_after, a.decide_first_rate,
                                    a.shown_rate, a.no_audit, now, a.root, a.include_reconstructed)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"{len(batch['questions'])} questions written to {a.out}; batch {batch['id']}")
    else:
        print(text, end="")
    return 0


def _reviews_verdicts(a: argparse.Namespace) -> int:
    n = reviews.import_verdicts(a.folder, a.choices, a.batch, a.rater, a.root)
    print(f"{n['added']} verdicts added, {n['superseded']} superseded, {n['unchanged']} unchanged")
    return 0


def _reviews_report(a: argparse.Namespace) -> int:
    cutoffs = tuple(float(x) for x in a.cutoffs.split(","))
    rep = reviews.report(a.folder, a.repo, a.subject, a.include_reconstructed, a.seeds, a.root, cutoffs, a.miss_target, a.alpha)
    print(reviews.render(rep), end="")
    if a.json:
        reviews.write_json(rep, a.json)
    return 0


def _reviews_seed_guard(a: argparse.Namespace) -> int:
    found = reviews.seed_guard(a.seeds, a.repo, a.rev)
    for sid, path, reason in found:
        print(f"seed {sid}: {path} {reason}")
    print(f"{len(found)} problem{'' if len(found) == 1 else 's'}")
    return 1 if found else 0


_REVIEWS = {"seed-guard": _reviews_seed_guard, "report": _reviews_report, "check": _reviews_check, "sample": _reviews_sample, "questions": _reviews_questions, "verdicts": _reviews_verdicts}


def _cmd_prices(_: argparse.Namespace) -> int:
    print(f"Prices dated {PRICE_TABLE_DATE}, USD per million tokens (input / output)")
    for p in providers():
        if p.kind == "paid":
            for m, pr in p.prices.items():
                print(f"{p.name:10} {m:26} {pr.input:g} / {pr.output:g}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ai-output-evals", description=__doc__)
    ap.add_argument("--version", action="version", version=f"ai-output-evals {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="run a program over case folders and score it")
    r.add_argument("cases", help="a case folder, or a folder of case folders")
    r.add_argument("--cmd", required=True, help="program with {case}, {out} and, optionally, {repeat} placeholders")
    r.add_argument("--held-out", action="store_true", help="run only the held-out cases (default: only the everyday cases)")
    r.add_argument("--repeats", type=int, default=1)
    r.add_argument("--condition", default="", help="label for this setup, kept on every row")
    r.add_argument("--provider", default="replay", choices=["replay", "local"])
    r.add_argument("--paid", metavar="PROVIDER", help="allow one paid provider's key (needs --model and --max-cost)")
    r.add_argument("--model", help="model the paid run is priced as")
    r.add_argument("--max-cost", type=float, help="hard cap in USD")
    r.add_argument("--est-output-tokens", type=int, default=4000)
    r.add_argument("--parallel", type=int, default=None, metavar="N", help="run at most N programs at once, repeats included (default: Inspect's own limit; a paid run always uses 1)")
    r.add_argument("--timeout", type=int, default=300)
    r.add_argument("--out", default="run.json")
    r.add_argument("--log-dir", default="logs")
    r.set_defaults(fn=_cmd_run)

    s = sub.add_parser("score", help="score one saved output against one case, without Inspect")
    s.add_argument("case")
    s.add_argument("output", help="an output.json file")
    s.add_argument("--details", action="store_true")
    s.set_defaults(fn=_cmd_score)

    b = sub.add_parser("baseline", help="summarise a run as a baseline file")
    b.add_argument("run")
    b.add_argument("-o", "--output", default="baseline.json")
    b.add_argument("--keep-outputs", metavar="OUTPUTS_FILE", help="also write the run's outputs to this file and record its name and hash, so a later release can rescore them")
    b.set_defaults(fn=_cmd_baseline)

    rs = sub.add_parser("rescore", help="score kept outputs again with this release's scorers; runs no program")
    rs.add_argument("outputs", help="an outputs file written by baseline --keep-outputs")
    rs.add_argument("--cases", required=True, help="the case folder the outputs were made from")
    rs.add_argument("--out", required=True, help="run file to write")
    rs.add_argument("--baseline", help="check the outputs file against the hash this baseline records")
    rs.set_defaults(fn=_cmd_rescore)

    c = sub.add_parser("compare", help="compare a run with a baseline; exit 1 if a score got worse or a case is missing")
    c.add_argument("run")
    c.add_argument("baseline")
    c.add_argument("--tolerance", type=float, default=0.0, help="smallest change that counts")
    c.set_defaults(fn=_cmd_compare)

    k = sub.add_parser("check", help="load and validate case folders; runs nothing; exit 1 if any is invalid")
    k.add_argument("cases", help="a case folder, or a folder of case folders")
    k.set_defaults(fn=_cmd_check)

    pk = sub.add_parser("picks", help="score a model that picks one labeled answer with a confidence, over all rows at once")
    pk.add_argument("picks", help="JSON Lines, one row per line: id and, per variant, each option's probability")
    pk.add_argument("--labels", required=True, help="one 'id label' per line")
    pk.add_argument("--accept", action="extend", nargs="+", default=[], metavar="LABEL=OPT[,OPT]", help="the options that are right for a label (default: the option with the label's name)")
    pk.add_argument("--default", metavar="OPTION", help="the answer to beat by always picking it; also counts the picks that overrule it")
    pk.add_argument("--rule", action="append", default=[], metavar="NAME=FILE", help="ids a rule shows for review, one per line")
    pk.add_argument("--average", action="append", default=[], metavar="NAME=V1,V2", help="add a variant, the mean of two variants")
    pk.add_argument("--order-pair", action="append", default=[], metavar="V1,V2", help="count the rows with the same pick in both variants")
    pk.add_argument("--cutoffs", default="0,0.5,0.7,0.9", help="confidence cutoffs (default: %(default)s)")
    pk.add_argument("--budget", type=int, metavar="N", help="rows a review can read (default: the first rule's row count)")
    pk.add_argument("--tally", action="extend", nargs="+", metavar="LABEL[+LABEL]", help="labels to count among the reviewed rows (default: each label)")
    pk.set_defaults(fn=_cmd_picks)

    rv = sub.add_parser("reviews", help="check, sample and ask about review records kept outside any repository")
    rvs = rv.add_subparsers(dest="reviews_command", required=True)
    rv.set_defaults(fn=_cmd_reviews)

    def folder_arg(p):
        p.add_argument("folder", help="the records folder")
        p.add_argument("--root", help="where paths inside records start (default: the setup's paths_relative_to)")

    rc = rvs.add_parser("check", help="validate every record; exit 1 on a problem, 2 when it cannot run")
    folder_arg(rc)
    rc.add_argument("--repo", help="also list commits with no review line")
    rc.add_argument("--branch", default="HEAD")
    rc.add_argument("--since", help="only commits after this one")
    rc.add_argument("--paths", nargs="+", default=[], metavar="GLOB", help="build paths a review line is expected for (needed with --repo)")
    rc.add_argument("--first-seen", action="store_true", help="also print each finding's first-seen wave")

    rsam = rvs.add_parser("sample", help="draw a seeded audit sample of dropped findings or unflagged items")
    folder_arg(rsam)
    rsam.add_argument("--subject", required=True)
    rsam.add_argument("--round", type=int)
    rsam.add_argument("--of", required=True, choices=["dropped", "unflagged"])
    rsam.add_argument("--rate", type=float, default=0.25)
    rsam.add_argument("--min", type=int, default=10)
    rsam.add_argument("--seed", type=int, required=True)
    rsam.add_argument("--strata", metavar="FILE", help="JSON object from item to stratum; each stratum draws on its own")
    rsam.add_argument("--seeds", metavar="DIR", help="seeds folder; its items stay out of the draw")
    rsam.add_argument("--include-reconstructed", action="store_true")

    rq = rvs.add_parser("questions", help="print the owner's blind question page as JSON and write its batch record")
    folder_arg(rq)
    rq.add_argument("--subject", required=True)
    rq.add_argument("--round", type=int, required=True)
    rq.add_argument("--seed", type=int, help="shuffle seed (default: the wave's seed)")
    rq.add_argument("--seeds", metavar="DIR")
    rq.add_argument("--repeat-rate", type=float, default=0.1)
    rq.add_argument("--repeat-after", type=int, default=14, help="days")
    rq.add_argument("--decide-first-rate", type=float, default=0.0)
    rq.add_argument("--shown-rate", type=float, default=0.0)
    rq.add_argument("--no-audit", action="store_true", help="ask without an audit draw of the round's drops")
    rq.add_argument("--include-reconstructed", action="store_true")
    rq.add_argument("--now", help="UTC time to count repeat ages from (default: now)")
    rq.add_argument("--out", help="write the JSON here instead of printing it")

    rr = rvs.add_parser("report", help="print the figures, each with its count, interval and the record ids behind it")
    folder_arg(rr)
    rr.add_argument("--repo", help="a git repository, to trace which passes saw a defect by commit ancestry")
    rr.add_argument("--subject")
    rr.add_argument("--seeds", metavar="DIR", help="seeds folder (needed when the setup says seeds: true)")
    rr.add_argument("--include-reconstructed", action="store_true")
    rr.add_argument("--cutoffs", default=",".join(str(c) for c in reviews.DEFAULT_CUTOFFS), help="confidence cutoffs (default: %(default)s)")
    rr.add_argument("--miss-target", type=float, metavar="T", help="choose each layer's cutoff: the last one whose miss rate is shown at most T by fixed-sequence testing")
    rr.add_argument("--alpha", type=float, default=0.05, help="the error level of that test and of the bounds (default: %(default)s)")
    rr.add_argument("--json", metavar="FILE", help="also write the figures as JSON, each number with its [id, weight] pairs")

    rg = rvs.add_parser("seed-guard", help="refuse a commit or release that holds a planted seed")
    rg.add_argument("--seeds", required=True, metavar="DIR", help="seeds folder")
    rg.add_argument("--rev", help="read this commit or tag's tree instead of the staged index")
    rg.add_argument("--repo", default=".", help="the repository to read (default: the current folder)")

    rvd = rvs.add_parser("verdicts", help="turn the page's picks into verdict records")
    rvd.add_argument("choices", help="the choices JSON from the page")
    rvd.add_argument("--folder", required=True)
    rvd.add_argument("--root")
    rvd.add_argument("--batch", required=True)
    rvd.add_argument("--rater", default="owner")

    pr = sub.add_parser("prices", help="show the dated price table")
    pr.set_defaults(fn=_cmd_prices)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
