import pytest

from ai_output_evals import guard
from ai_output_evals.providers import Provider, get_provider, register_provider

PARENT = {
    "PATH": "/usr/bin",
    "HOME": "/var/empty",
    "LANG": "en_US.UTF-8",
    "ANTHROPIC_API_KEY": "sk-ant-fake",
    "OPENAI_API_KEY": "sk-fake",
    "GEMINI_API_KEY": "g-fake",
    "GOOGLE_API_KEY": "g2-fake",
    "AWS_SECRET_ACCESS_KEY": "aws-fake",
    "GITHUB_TOKEN": "ghp_fake",
    "MY_SERVICE_PASSWORD": "pw",
    "AI_OUTPUT_EVALS_CONDITION": "a",
}


def test_keys_are_removed_by_default():
    env = guard.build_env(PARENT)
    assert set(env) == {"PATH", "HOME", "LANG", "AI_OUTPUT_EVALS_CONDITION", "AI_OUTPUT_EVALS_PROVIDER"}
    assert env["AI_OUTPUT_EVALS_PROVIDER"] == "replay"


def test_scrub_reports_what_it_removed():
    _, removed = guard.scrub_env(PARENT)
    assert "ANTHROPIC_API_KEY" in removed and "MY_SERVICE_PASSWORD" in removed and "PATH" not in removed


def plan(**kw):
    args = dict(provider="anthropic", model="claude-sonnet-5-5", max_cost=1.0, runs=4, est_input_tokens=1000)
    args.update(kw)
    return guard.plan_paid(**args)


@pytest.mark.parametrize("cap", [None, 0, -1])
def test_paid_refuses_without_a_positive_cap(cap):
    with pytest.raises(guard.GuardError, match="max-cost"):
        plan(max_cost=cap)


def test_paid_refuses_without_model_or_with_unpriced_model_or_non_paid_provider():
    with pytest.raises(guard.GuardError, match="--model"):
        plan(model=None)
    with pytest.raises(guard.GuardError, match="no price on file"):
        plan(model="claude-unknown")
    with pytest.raises(guard.GuardError, match="not paid"):
        plan(provider="replay")
    with pytest.raises(KeyError):
        plan(provider="nobody")


def test_estimate_uses_the_price_table():
    p = plan(runs=10, est_input_tokens=1_000_000, est_output_tokens=100_000)
    assert p.est_run_cost == pytest.approx(2.0 + 1.0)  # sonnet 5.5: $2 in, $10 out per million
    assert p.est_total == pytest.approx(30.0)
    assert "spend 1.00 on anthropic" in p.summary()


def test_long_prompt_price_tier():
    price = get_provider("anthropic").prices["claude-haiku-5-5"]
    assert price.cost(100_000, 0) == pytest.approx(0.01)
    assert price.cost(100_001, 0) == pytest.approx(0.0500005)


def test_confirmation_must_match_exactly_and_needs_a_terminal(capsys):
    p = plan()
    with pytest.raises(guard.GuardError, match="terminal"):
        guard.confirm(p, input_fn=lambda _: p.confirmation_phrase, interactive=False)
    with pytest.raises(guard.GuardError, match="did not match"):
        guard.confirm(p, input_fn=lambda _: "yes", interactive=True)
    guard.confirm(p, input_fn=lambda _: p.confirmation_phrase, interactive=True)
    assert "hard cap" in capsys.readouterr().err


def test_paid_env_passes_exactly_one_key_and_only_after_confirmation():
    p = plan()
    with pytest.raises(guard.GuardError, match="not confirmed"):
        guard.build_env(PARENT, p, confirmed=False)
    env = guard.build_env(PARENT, p, confirmed=True, provider_name="anthropic")
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-fake"
    assert not {"OPENAI_API_KEY", "GEMINI_API_KEY", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY"} & set(env)
    assert env["AI_OUTPUT_EVALS_PROVIDER"] == "anthropic" and env["AI_OUTPUT_EVALS_MODEL"] == "claude-sonnet-5-5"


def test_paid_env_refuses_when_the_key_is_not_set():
    with pytest.raises(guard.GuardError, match="not set"):
        guard.build_env({"PATH": "x"}, plan(), confirmed=True)


def test_ledger_stops_at_the_cap_using_reported_tokens():
    p = plan(max_cost=1.0, est_input_tokens=100_000, est_output_tokens=10_000)  # $0.30 per run estimated
    led = guard.Ledger(p)
    assert led.allow_next()
    # reported: 200k in + 20k out at $2/$10 = $0.60
    assert led.record({"input_tokens": 200_000, "output_tokens": 20_000}) == pytest.approx(0.6)
    assert led.allow_next()  # 0.6 + 0.3 <= 1.0
    led.record({"input_tokens": 200_000, "output_tokens": 20_000})  # now 1.2 >= cap
    assert not led.allow_next()
    assert led.stopped


def test_ledger_charges_thinking_tokens_at_the_output_price():
    p = plan(max_cost=1.0, est_input_tokens=100_000, est_output_tokens=10_000)
    led = guard.Ledger(p)
    # 200k in + (20k out + 30k thinking) at $2/$10 = $0.40 + $0.50
    assert led.record({"input_tokens": 200_000, "output_tokens": 20_000, "thinking_tokens": 30_000}) == pytest.approx(0.9)
    # null is the same as not reported
    assert led.record({"input_tokens": 200_000, "output_tokens": 20_000, "thinking_tokens": None}) == pytest.approx(0.6)


@pytest.mark.parametrize("thinking", [-1, 1.5, "10", True])
def test_ledger_charges_the_estimate_when_thinking_tokens_are_invalid(thinking):
    p = plan(max_cost=1.0, est_input_tokens=100_000, est_output_tokens=10_000)
    led = guard.Ledger(p)
    assert led.record({"input_tokens": 100, "output_tokens": 10, "thinking_tokens": thinking}) == pytest.approx(p.est_run_cost)


def test_ledger_charges_the_estimate_when_tokens_are_not_reported():
    p = plan(max_cost=1.0, est_input_tokens=100_000, est_output_tokens=10_000)
    led = guard.Ledger(p)
    assert led.record({}) == pytest.approx(p.est_run_cost)
    assert led.record(None) == pytest.approx(p.est_run_cost)
    assert led.record({}) == pytest.approx(p.est_run_cost)
    assert not led.allow_next()


@pytest.mark.parametrize(
    "meta",
    [
        {"input_tokens": -1_000_000_000, "output_tokens": 0},
        {"input_tokens": 100, "output_tokens": -1},
        {"input_tokens": True, "output_tokens": True},
        {"input_tokens": 100, "output_tokens": 1.5},
        {"input_tokens": "100", "output_tokens": 10},
    ],
)
def test_ledger_charges_the_estimate_when_tokens_are_invalid(meta):
    p = plan(max_cost=1.0, est_input_tokens=100_000, est_output_tokens=10_000)
    led = guard.Ledger(p)
    assert led.allow_next()
    assert led.record(meta) == pytest.approx(p.est_run_cost)
    assert led.spent == pytest.approx(p.est_run_cost) and led.reserved == 0


def test_invalid_tokens_cannot_make_room_under_the_cap():
    # Three runs at the $0.30 estimate fill a $1.00 cap; a negative report must not reopen it.
    p = plan(max_cost=1.0, est_input_tokens=100_000, est_output_tokens=10_000)
    led = guard.Ledger(p)
    for _ in range(3):
        assert led.allow_next()
        led.record({"input_tokens": -10**9, "output_tokens": -10**9})
    assert not led.allow_next()


def test_zero_tokens_are_a_valid_report():
    led = guard.Ledger(plan(max_cost=1.0))
    assert led.record({"input_tokens": 0, "output_tokens": 0}) == 0.0


def test_free_runs_have_no_ledger_limit():
    led = guard.Ledger(None)
    assert led.allow_next() and led.record({"input_tokens": 10**9, "output_tokens": 10**9}) == 0.0


def test_new_providers_plug_in():
    register_provider(Provider("local-test", "local"))
    assert get_provider("local-test").kind == "local"
    env = guard.build_env(PARENT, provider_name="local-test")
    assert "ANTHROPIC_API_KEY" not in env and env["AI_OUTPUT_EVALS_PROVIDER"] == "local-test"


def test_overlapping_runs_cannot_pass_the_cap_together():
    # est_run_cost is $0.30 and the cap $1.00: only three runs fit, however many ask before any finishes.
    p = plan(max_cost=1.0, est_input_tokens=100_000, est_output_tokens=10_000)
    led = guard.Ledger(p)
    granted = [led.allow_next() for _ in range(6)]
    assert granted == [True, True, True, False, False, False]
    assert not led.stopped  # in-flight runs may still settle below their estimate
    led.record({"input_tokens": 1000, "output_tokens": 100})  # cheap; frees room
    assert led.allow_next()


def test_a_run_without_reported_tokens_frees_its_reservation_at_the_estimate():
    p = plan(max_cost=0.4, est_input_tokens=100_000, est_output_tokens=10_000)
    led = guard.Ledger(p)
    assert led.allow_next() and not led.allow_next()
    assert led.record(None) == p.est_run_cost
    assert led.reserved == 0 and led.spent == p.est_run_cost
