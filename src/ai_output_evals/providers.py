"""Provider slots and the dated price table behind the money guard.

A provider is one of three kinds: ``replay`` (recorded outputs, no network), ``local`` (a model on this
machine) or ``paid`` (a hosted API billed per token). Only ``paid`` providers ever receive a key.
Register more with ``register_provider``; prices for a paid model must be in the table or the run is refused.
"""

from __future__ import annotations

from dataclasses import dataclass, field

PRICE_TABLE_DATE = "2026-11-18"


@dataclass(frozen=True)
class Price:
    """USD per million tokens. ``long_*`` apply when a prompt is longer than ``long_over`` tokens."""

    input: float
    output: float
    long_input: float | None = None
    long_output: float | None = None
    long_over: int = 100_000

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        long = self.long_input is not None and input_tokens > self.long_over
        i = self.long_input if long else self.input
        o = self.long_output if long else self.output
        return (input_tokens * i + output_tokens * o) / 1_000_000


@dataclass(frozen=True)
class Provider:
    name: str
    kind: str  # "replay" | "local" | "paid"
    env_vars: tuple[str, ...] = ()  # the only variables a paid run may pass through, first one set wins
    prices: dict[str, Price] = field(default_factory=dict)
    price_source: str = ""


_PROVIDERS: dict[str, Provider] = {}


def register_provider(p: Provider) -> None:
    _PROVIDERS[p.name] = p


def get_provider(name: str) -> Provider:
    try:
        return _PROVIDERS[name]
    except KeyError:
        raise KeyError(f"unknown provider {name!r}; known: {', '.join(sorted(_PROVIDERS))}") from None


def providers() -> list[Provider]:
    return sorted(_PROVIDERS.values(), key=lambda p: p.name)


register_provider(Provider("replay", "replay"))
register_provider(Provider("local", "local"))
# Prices as published on 2026-11-18. Gemini 3.8 Flash is entered at the higher rate that applies from
# 2027-01-01 so the estimate stays safe after the change.
register_provider(
    Provider(
        "anthropic",
        "paid",
        ("ANTHROPIC_API_KEY",),
        {
            "claude-fable-5-2": Price(8, 40),
            "claude-opus-5-5": Price(4, 20),
            "claude-sonnet-5-5": Price(2, 10),
            "claude-haiku-5-5": Price(0.10, 0.50, 0.50, 2.50),
        },
        "https://platform.claude.com/docs/en/about-claude/pricing",
    )
)
register_provider(
    Provider(
        "google",
        "paid",
        ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        {
            "gemini-3.5-flash-lite": Price(0.30, 2.50),
            "gemini-3.8-flash": Price(1.50, 7.50),
            "gemini-3.1-pro-preview": Price(2, 12, 4, 18, 200_000),
        },
        "https://ai.google.dev/gemini-api/docs/pricing",
    )
)
