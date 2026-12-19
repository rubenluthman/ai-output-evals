"""The money guard. See docs/decisions/001-money-guard.md for why it exists.

1. Every program runs with API-key-like environment variables removed.
2. A paid run needs a provider, a model with a known price, a positive cap, and a confirmation typed by
   a person at a terminal. Only that provider's key is then passed on.
3. Spending is tracked from the token counts the program reports and stops at the cap.
"""

from __future__ import annotations

import os
import re
import sys
import threading
from dataclasses import dataclass
from typing import Callable, Mapping

from .providers import PRICE_TABLE_DATE, Provider, get_provider

_KEYISH = re.compile(
    r"(API[_-]?KEY|SECRET|TOKEN|PASSW(OR)?D|CREDENTIAL|PRIVATE[_-]?KEY|ACCESS[_-]?KEY|AUTH)", re.I
)
_PROVIDER_PREFIXES = (
    "ANTHROPIC", "OPENAI", "GEMINI", "GOOGLE", "VERTEX", "AWS_", "AZURE", "MISTRAL", "COHERE",
    "GROQ", "XAI_", "DEEPSEEK", "HF_", "HUGGINGFACE", "OPENROUTER", "TOGETHER", "REPLICATE",
    "PERPLEXITY", "FIREWORKS", "GITHUB", "GH_", "NPM_", "HELICONE", "PORTKEY", "LITELLM",
)


class GuardError(Exception):
    """A paid run was refused. The message says what is missing."""


def is_keyish(name: str) -> bool:
    return bool(_KEYISH.search(name)) or name.upper().startswith(_PROVIDER_PREFIXES)


def scrub_env(env: Mapping[str, str]) -> tuple[dict[str, str], list[str]]:
    """Return the environment without key-like variables, and the sorted names removed."""
    kept = {k: v for k, v in env.items() if not is_keyish(k)}
    removed = sorted(k for k in env if k not in kept)
    return kept, removed


@dataclass(frozen=True)
class PaidPlan:
    provider: Provider
    model: str
    max_cost: float
    runs: int
    est_input_tokens: int  # per run
    est_output_tokens: int  # per run, thinking included

    @property
    def est_run_cost(self) -> float:
        return self.provider.prices[self.model].cost(self.est_input_tokens, self.est_output_tokens)

    @property
    def est_total(self) -> float:
        return self.est_run_cost * self.runs

    @property
    def confirmation_phrase(self) -> str:
        return f"spend {self.max_cost:.2f} on {self.provider.name}"

    def summary(self) -> str:
        return (
            f"Paid run on {self.provider.name} / {self.model}\n"
            f"  runs: {self.runs} (cases x repeats)\n"
            f"  rough estimate: ${self.est_total:.4f} "
            f"({self.est_input_tokens} input + {self.est_output_tokens} output tokens per run, "
            f"prices dated {PRICE_TABLE_DATE}, from {self.provider.price_source})\n"
            f"  hard cap: ${self.max_cost:.2f}; the run stops once reported spend reaches it\n"
            f"  key passed to the program: {' or '.join(self.provider.env_vars)} and nothing else\n"
            f"Type exactly: {self.confirmation_phrase}"
        )


def plan_paid(
    provider: str,
    model: str | None,
    max_cost: float | None,
    runs: int,
    est_input_tokens: int,
    est_output_tokens: int = 4000,
) -> PaidPlan:
    p = get_provider(provider)
    if p.kind != "paid":
        raise GuardError(f"provider {provider!r} is {p.kind}, not paid; drop --paid")
    if max_cost is None or not max_cost > 0:
        raise GuardError("a paid run needs --max-cost greater than zero")
    if not model:
        raise GuardError("a paid run needs --model")
    if model not in p.prices:
        raise GuardError(
            f"no price on file for {provider}/{model}; known models: {', '.join(sorted(p.prices))}"
        )
    if runs < 1:
        raise GuardError("nothing to run")
    return PaidPlan(p, model, float(max_cost), runs, est_input_tokens, est_output_tokens)


def confirm(
    plan: PaidPlan,
    input_fn: Callable[[str], str] | None = None,
    interactive: bool | None = None,
    out=None,
) -> None:
    """Show the estimate and require the typed phrase. Raises GuardError unless it matches exactly.

    There is no flag that skips this: a run without a terminal is refused.
    """
    if interactive is None:
        interactive = sys.stdin.isatty()
    if not interactive:
        raise GuardError("a paid run must be confirmed by typing at a terminal; none is attached")
    print(plan.summary(), file=out or sys.stderr)
    if (input_fn or input)("> ").strip() != plan.confirmation_phrase:
        raise GuardError("confirmation did not match; nothing was spent")


def build_env(
    parent: Mapping[str, str],
    plan: PaidPlan | None = None,
    confirmed: bool = False,
    provider_name: str = "replay",
) -> dict[str, str]:
    """The environment a program runs with: scrubbed, plus one provider's key after confirmation."""
    env, _ = scrub_env(parent)
    if plan is not None:
        if not confirmed:
            raise GuardError("paid plan was not confirmed")
        for var in plan.provider.env_vars:
            if parent.get(var):
                env[var] = parent[var]
                break
        else:
            raise GuardError(f"{' or '.join(plan.provider.env_vars)} is not set")
        env["AI_OUTPUT_EVALS_PROVIDER"] = plan.provider.name
        env["AI_OUTPUT_EVALS_MODEL"] = plan.model
    else:
        env["AI_OUTPUT_EVALS_PROVIDER"] = provider_name
    return env


def _is_count(x: object) -> bool:
    # The program under test reports these, so they are untrusted: a negative count would lower spend,
    # and bool is a subclass of int.
    return type(x) is int and x >= 0


class Ledger:
    """Running total of spend. A run whose token counts are missing or invalid is charged the full estimate."""

    def __init__(self, plan: PaidPlan | None):
        self.plan = plan
        self.spent = 0.0
        self.reserved = 0.0  # estimates of runs that started and have not been recorded yet
        self.stopped = False
        self._lock = threading.Lock()

    def allow_next(self) -> bool:
        """Ask to start one run. A yes reserves its estimate until ``record`` settles it,
        so runs that overlap cannot together pass the cap."""
        if self.plan is None:
            return True
        with self._lock:
            if self.stopped or self.spent + self.plan.est_run_cost > self.plan.max_cost:
                self.stopped = True
                return False
            if self.spent + self.reserved + self.plan.est_run_cost > self.plan.max_cost:
                return False  # in-flight runs hold the room; this one is skipped, the cap is not yet reached
            self.reserved += self.plan.est_run_cost
            return True


    def record(self, meta: Mapping[str, object] | None) -> float:
        if self.plan is None:
            return 0.0
        price = self.plan.provider.prices[self.plan.model]
        meta = meta or {}
        i, o = meta.get("input_tokens"), meta.get("output_tokens")
        # Some providers report thinking apart from the answer and bill both as output. A program that
        # already counts thinking in output_tokens and sends it again is charged twice, which errs safe.
        t = meta.get("thinking_tokens")
        if _is_count(i) and _is_count(o) and (t is None or _is_count(t)):
            cost = price.cost(i, o + (t or 0))
        else:
            cost = self.plan.est_run_cost
        with self._lock:
            self.reserved = max(0.0, self.reserved - self.plan.est_run_cost)
            self.spent += cost
            if self.spent >= self.plan.max_cost:
                self.stopped = True
        return cost


def parent_env() -> dict[str, str]:
    return dict(os.environ)
