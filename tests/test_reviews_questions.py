"""Tests for ``reviews sample``, ``questions`` and ``verdicts``. The scenario is in test_reviews_support.py.

By hand, in round 1 of that scenario: the one surviving judgeable finding is f1 (item-a); the dropped
findings the owner can judge are f2 (item-b), f3 (item-c) and f5 (item-e), in file order; f4 is in a
category the owner cannot judge and f6 is merged into f1. Items no layer raised a finding on: item-g
and item-h. With rate 1 and minimum 0 an audit draws all of a population.
"""

import json
import re
from datetime import UTC, datetime

import pytest
from test_reviews_support import ITEMS, build, finding, judgment, lines, review_record, round_one, seeds_folder, sha

from ai_output_evals import reviews
from ai_output_evals.cli import main

NOW = datetime(2026, 12, 18, tzinfo=UTC)


def audited(tmp_path, **kw):
    folder = round_one(tmp_path, **kw)
    reviews.sample(folder, "subj", "dropped", 1.0, 0, 1, rnd=1)
    reviews.sample(folder, "subj", "unflagged", 1.0, 0, 1, rnd=1)
    return folder


def ask(folder, **kw):
    text, batch = reviews.questions(folder, "subj", 1, now=NOW, **kw)
    return json.loads(text), batch


def items_of(page):
    return sorted(q["item"] for q in page["questions"])


def test_the_dropped_population_is_the_judgeable_dropped_findings_in_file_order(tmp_path):
    folder = round_one(tmp_path)
    st = reviews.load_state(folder)
    assert [f["id"] for f in reviews.population(st, "dropped", "subj", 1)] == ["f2", "f3", "f5"]
    assert [p["item"] for p in reviews.population(st, "unflagged", "subj", 1)] == ["item-g", "item-h"]


def test_a_dropped_finding_in_a_category_the_owner_cannot_judge_is_not_in_the_dropped_population(tmp_path):
    folder = round_one(tmp_path)
    # f7 is a cat-3 finding the reviewer drops: cat-3 is not judgeable, so the population stays f2, f3, f5.
    reviews.append(folder, {"kind": "finding", "id": "f7", "review": "r1", "item": "item-i", "category": "cat-3",
                            "location": "x", "confidence": None, "confidence_kind": "none", "claim": "claim"})
    reviews.append(folder, {"kind": "judgment", "id": "j8", "review": "r2", "finding": "f7", "call": "drop",
                            "reason": "because", "confidence": 0.8, "confidence_kind": "stated"})
    st = reviews.load_state(folder)
    assert [f["id"] for f in reviews.population(st, "dropped", "subj", 1)] == ["f2", "f3", "f5"]


def test_questions_leave_out_a_category_the_owner_cannot_judge_and_merged_findings(tmp_path):
    page, _ = ask(audited(tmp_path))
    assert items_of(page) == ["item-a", "item-b", "item-c", "item-e", "item-g", "item-h"]  # not item-d (cat-3), not item-f (merged)


def test_the_page_tells_no_layer_call_confidence_claim_category_or_finding_id(tmp_path):
    folder = round_one(tmp_path)
    reviews.sample(folder, "subj", "dropped", 1.0, 0, 1, rnd=1)
    reviews.sample(folder, "subj", "unflagged", 1.0, 0, 1, rnd=1)
    text, _ = reviews.questions(folder, "subj", 1, now=NOW)
    page = json.loads(text)
    assert all(set(q) <= {"id", "item", "master", "features", "text", "place_note", "location"} for q in page["questions"])
    assert [q["id"] for q in page["questions"]] == [f"q0{i}" for i in range(1, 7)]
    # The page's random hex ids can hold "f2" inside a longer token, so finding ids are matched as whole tokens.
    for fid in ("f1", "f2", "f3", "f5"):
        assert not re.search(rf"\b{fid}\b", text), fid
    for word in ("checks", "reviewer", "final", "claim", "keep", "drop", "confidence", "cat-", "seed", "surfaced", "sample", "source"):
        assert word not in text, word


def test_a_round_with_drops_and_no_audit_is_refused_unless_asked_to_go_on(tmp_path):
    folder = round_one(tmp_path)
    with pytest.raises(reviews.ReviewsError, match="audit"):
        reviews.questions(folder, "subj", 1, now=NOW)
    reviews.sample(folder, "subj", "dropped", 1.0, 0, 1, rnd=1)
    with pytest.raises(reviews.ReviewsError, match="unflagged"):
        reviews.questions(folder, "subj", 1, now=NOW)
    page, _ = ask(folder, no_audit=True)
    assert items_of(page) == ["item-a", "item-b", "item-c", "item-e"]  # the dropped audit's draw; no unflagged draw


def test_the_batch_record_maps_every_question_id_back(tmp_path):
    folder = audited(tmp_path)
    page, batch = ask(folder)
    mapped = batch["questions"]
    assert list(mapped) == [q["id"] for q in page["questions"]]
    by_item = {q["item"]: mapped[q["id"]] for q in page["questions"]}
    assert by_item["item-a"] == {"finding": "f1", "source": "surfaced", "mode": "blind"}
    assert {k: by_item[k]["finding"] for k in ("item-b", "item-c", "item-e")} == {"item-b": "f2", "item-c": "f3", "item-e": "f5"}
    assert {k: by_item[k]["source"] for k in by_item} == {"item-a": "surfaced", "item-b": "dropped_sample", "item-c": "dropped_sample",
                                                         "item-e": "dropped_sample", "item-g": "unflagged_sample", "item-h": "unflagged_sample"}
    stored = reviews.load_state(folder).by_id[batch["id"]]
    assert stored == batch and stored["questions_sha256"] == sha(json.dumps(page, ensure_ascii=False, indent=2) + "\n")
    assert reviews.check(folder).problems == []


def test_the_same_seed_gives_the_same_page_and_other_seeds_differ(tmp_path):
    folder = audited(tmp_path)
    order = lambda seed: [q["item"] for q in ask(folder, seed=seed)[0]["questions"]]  # noqa: E731
    assert order(3) == order(3)
    assert len({tuple(order(s)) for s in range(10)}) > 1


def test_the_audit_draw_of_10_from_50_drops_is_seeded(tmp_path):
    folder = build(tmp_path)
    for i in range(50):
        finding(folder, f"d{i}", f"item-{i}")
        judgment(folder, f"jd{i}", "r2", f"d{i}", "drop")
    st = reviews.load_state(folder)
    pop = [f["id"] for f in reviews.population(st, "dropped", "subj", 1)]
    assert len(pop) == 50
    draws = []
    for seed in (1, 1, 2, 3, 4, 5, 6):  # one seed twice, then 5 others
        sub = tmp_path / f"copy{len(draws)}"
        sub.mkdir()
        (sub / "records.jsonl").write_text((folder / "records.jsonl").read_text())
        rec = reviews.sample(sub, "subj", "dropped", 0.2, 10, seed, rnd=1)[0]
        assert len(rec["drawn"]) == 10 and set(rec["drawn"]) <= set(pop)
        draws.append(rec["drawn"])
    assert draws[0] == draws[1]
    assert all(draws[0] != d for d in draws[2:])


def test_a_draw_never_weighs_more_than_all_of_the_population(tmp_path):
    folder = round_one(tmp_path)
    # rate 0.25 of 3 is 1, the minimum 10 is more than the population: all 3 are drawn
    rec = reviews.sample(folder, "subj", "dropped", 0.25, 10, 5, rnd=1)[0]
    assert sorted(rec["drawn"]) == ["f2", "f3", "f5"] and rec["population"] == ["f2", "f3", "f5"]
    assert reviews.sample_size(0.1, 0, 30) == 3 and reviews.sample_size(0.25, 10, 12) == 10
    with pytest.raises(reviews.ReviewsError, match="exists"):
        reviews.sample(folder, "subj", "dropped", 0.25, 10, 5, rnd=1)


def test_sampling_by_stratum_draws_each_stratum_on_its_own(tmp_path):
    folder = round_one(tmp_path)
    strata = {"item-b": "g1", "item-c": "g2", "item-e": "g1"}
    written = reviews.sample(folder, "subj", "dropped", 1.0, 0, 9, rnd=1, strata=strata)
    assert {r["stratum"]: r["population"] for r in written} == {"g1": ["f2", "f5"], "g2": ["f3"]}
    assert {r["stratum"]: sorted(r["drawn"]) for r in written} == {"g1": ["f2", "f5"], "g2": ["f3"]}
    assert reviews.check(folder).problems == []


def test_seeded_items_get_a_whole_item_question_and_stay_out_of_the_other_draws(tmp_path):
    folder = round_one(tmp_path)
    seeds = seeds_folder(tmp_path)
    finding(folder, "fs", "item-s")  # a layer raised the seeded item: it is no ordinary question
    reviews.append(folder, review_record("r9", "checks", scope=[*ITEMS, "item-s"]))
    st = reviews.load_state(folder)
    assert [p["item"] for p in reviews.population(st, "unflagged", "subj", 1)] == ["item-g", "item-h"]
    reviews.sample(folder, "subj", "dropped", 1.0, 0, 1, rnd=1, seeds_dir=seeds)
    reviews.sample(folder, "subj", "unflagged", 1.0, 0, 1, rnd=1, seeds_dir=seeds)
    page, batch = ask(folder, seeds_dir=seeds)
    assert items_of(page) == ["item-a", "item-b", "item-c", "item-e", "item-g", "item-h", "item-s"]
    q = next(q for q in page["questions"] if q["item"] == "item-s")
    assert set(q) == {"id", "item"} and batch["questions"][q["id"]]["source"] == "seed"
    assert "seed" not in json.dumps(page)


def test_decide_first_gives_each_chosen_finding_two_questions_in_a_row(tmp_path):
    folder = audited(tmp_path)
    page, batch = ask(folder, decide_first_rate=0.5)
    qs = page["questions"]
    assert len(qs) == 6 + 2  # 4 finding questions are eligible, half of them asked twice
    flagged = [i for i, q in enumerate(qs) if "flags" in q]
    assert len(flagged) == 2
    for i in flagged:
        first, second = qs[i - 1], qs[i]
        assert "flags" not in first and first["item"] == second["item"]
        assert batch["questions"][second["id"]] == {**batch["questions"][first["id"]], "mode": "decide_first_shown", "after": first["id"]}
        assert second["flags"]["claim"] == f"claim about {second['item']}"


def test_the_shown_arm_adds_the_flags_from_the_start(tmp_path):
    page, batch = ask(audited(tmp_path), shown_rate=0.25)
    flagged = [q for q in page["questions"] if "flags" in q]
    assert len(page["questions"]) == 6 and len(flagged) == 1
    assert batch["questions"][flagged[0]["id"]]["mode"] == "shown"
    flags = flagged[0]["flags"]
    assert flags["calls"] and "raised_by" not in flags and all(set(c) == {"call", "confidence"} for c in flags["calls"])
    # no layer name anywhere in the flags, however it is nested
    assert not {"checks", "reviewer", "final"} & set(re.findall(r'"([^"]*)"', json.dumps(flags)))


def picks(page, **over):
    return {q["id"]: {"pick": "defect", "basis": "objective", "note": f"n-{q['id']}", "at": "2026-12-18T10:00:00Z", **over.get(q["id"], {})}
            for q in page["questions"]}


def test_verdicts_import_twice_adds_nothing_and_an_edit_adds_only_the_changed_pick(tmp_path):
    folder = audited(tmp_path)
    page, batch = ask(folder)
    choices = tmp_path / "choices.json"
    choices.write_text(json.dumps(picks(page)))
    assert reviews.import_verdicts(folder, choices, batch["id"]) == {"added": 6, "unchanged": 0, "superseded": 0}
    before = len(lines(folder))
    assert reviews.import_verdicts(folder, choices, batch["id"]) == {"added": 0, "unchanged": 6, "superseded": 0}
    assert len(lines(folder)) == before
    choices.write_text(json.dumps(picks(page, q02={"pick": "fine"})))
    assert reviews.import_verdicts(folder, choices, batch["id"]) == {"added": 0, "unchanged": 5, "superseded": 1}
    assert len(lines(folder)) == before + 1
    st = reviews.load_state(folder)
    new = json.loads(lines(folder)[-1])
    assert new["call"] == "fine" and new["choices_file"]["question"] == "q02" and st.by_id[new["supersedes"]]["call"] == "defect"
    assert len(st.live("verdict")) == 6
    assert reviews.check(folder).problems == []


def test_verdicts_set_flags_shown_and_revises_for_decide_first(tmp_path):
    folder = audited(tmp_path)
    page, batch = ask(folder, decide_first_rate=0.5)
    choices = tmp_path / "choices.json"
    choices.write_text(json.dumps(picks(page)))
    assert reviews.import_verdicts(folder, choices, batch["id"])["added"] == 8
    verdicts = {v["choices_file"]["question"]: v for v in reviews.load_state(folder).live("verdict")}
    for q in page["questions"]:
        v, entry = verdicts[q["id"]], batch["questions"][q["id"]]
        assert v["flags_shown"] == ("flags" in q)
        if "flags" in q:
            assert v["revises"] == verdicts[entry["after"]]["id"]
        else:
            assert "revises" not in v
    assert reviews.check(folder).problems == []


def test_verdicts_refuse_unknown_questions_and_a_missing_basis(tmp_path):
    folder = audited(tmp_path)
    page, batch = ask(folder)
    choices = tmp_path / "choices.json"
    choices.write_text(json.dumps({"q99": {"pick": "defect", "basis": "taste", "at": "2026-12-18T10:00:00Z"}}))
    with pytest.raises(reviews.ReviewsError, match="did not ask"):
        reviews.import_verdicts(folder, choices, batch["id"])
    choices.write_text(json.dumps({"q01": {"pick": "defect", "at": "2026-12-18T10:00:00Z"}}))
    with pytest.raises(reviews.ReviewsError, match="basis"):
        reviews.import_verdicts(folder, choices, batch["id"])
    assert not any('"verdict"' in x for x in lines(folder))


def test_a_repeat_asks_again_only_verdicts_at_least_14_days_old(tmp_path):
    folder = round_one(tmp_path)
    for vid, fid, day in (("v-old", "f2", "2026-11-01"), ("v-young", "f5", "2026-12-15")):
        reviews.append(folder, {"kind": "verdict", "id": vid, "finding": fid, "call": "defect", "basis": "objective", "flags_shown": False,
                                "picked_at": f"{day}T10:00:00Z"})
    page, batch = ask(folder, no_audit=True, repeat_rate=1.0)
    assert items_of(page) == ["item-a", "item-b"]  # f1 surfaced, and f2 again; not f5, 3 days old
    repeat = next(e for e in batch["questions"].values() if e["source"] == "repeat")
    assert repeat == {"finding": "f2", "source": "repeat", "repeat_of": "v-old", "mode": "blind"}
    page2, _ = ask(folder, no_audit=True, repeat_rate=1.0, repeat_after=60)
    assert items_of(page2) == ["item-a"]


def test_the_cli_runs_the_three_commands(tmp_path, capsys):
    folder = round_one(tmp_path)
    assert main(["reviews", "sample", str(folder), "--subject", "subj", "--round", "1", "--of", "dropped", "--rate", "1", "--min", "0", "--seed", "1"]) == 0
    assert main(["reviews", "sample", str(folder), "--subject", "subj", "--round", "1", "--of", "unflagged", "--rate", "1", "--min", "0", "--seed", "1"]) == 0
    out = tmp_path / "page.json"
    assert main(["reviews", "questions", str(folder), "--subject", "subj", "--round", "1", "--out", str(out)]) == 0
    page = json.loads(out.read_text())
    choices = tmp_path / "choices.json"
    choices.write_text(json.dumps(picks(page)))
    assert main(["reviews", "verdicts", str(choices), "--folder", str(folder), "--batch", page["batch"]]) == 0
    assert "6 verdicts added" in capsys.readouterr().out
    assert main(["reviews", "questions", str(folder), "--subject", "nobody", "--round", "1"]) == 2
