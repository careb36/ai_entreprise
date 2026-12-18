"""A model's price per million tokens, from the model catalogue (models.dev).

``price_for(model, provider)`` finds the catalogue entry a turn was served by
and returns its ``cost_input`` / ``cost_output`` (US dollars per million
input and output tokens), and ``cache_hit``, the input price of a prompt
token served from the provider's context cache, when the catalogue
(``cost_cache_read``) or the published page gives one; or no price with the
reason. The rules, most
specific first:

1. the provider the proxy named (``deepseek``, ``gemini``, ``qwen``,
   ``nebius``; mapped onto the catalogue's ids by ``PROXY_PROVIDERS``) or a
   company connection's models.dev provider (``connection_provider``);
2. a model id written ``<provider>/<model>`` whose prefix is a catalogue
   provider.
   When the serving provider is known and does not price the model, the
   answer is ``price_unknown``: another provider's price is not its own
   (a local ``openai-compatible`` server is never priced as a cloud one);
3. otherwise, every provider that lists the model id: one price among
   them is the price, different prices are ``price_ambiguous``, none is
   ``price_unknown``.

A free model is priced 0 only when the catalogue says 0; a model the
catalogue does not price is never taken for free.

The default team's two DeepSeek models are priced from DeepSeek's own pricing
page instead (``PUBLISHED_PRICES``), which models.dev lags: the peak price,
input on a cache miss and on a cache hit.
``deepseek-v4-flash`` is a retired name DeepSeek still accepts and serves with
``deepseek-flash``, so it is priced as that.

The time of the call decides the rate (``at_time``): a provider whose page
halves its prices outside its peak hours (``OFF_PEAK_PRESETS``) is charged
half for a call made off-peak, by the same published hours and holiday
calendar as the run window's preset (``services/contracts/run_window.py``).
A call without a time is charged the peak price, so a report never
under-states.

``cents`` charges the input at the cache-hit price only for the tokens the
provider reported as hits, and only when the price has one; every other input
token is charged the cache-miss price (``input``), as before, so a turn
without the split is never under-stated.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from services.contracts import run_window
from services.models import model_catalog
from services.platform import run_window_setting

# The proxy's provider names (``llm-proxy/app.py``) → models.dev provider ids.
PROXY_PROVIDERS: dict[str, str] = {
    "gemini": "google",
    "qwen": "alibaba",
    "deepseek": "deepseek",
    "nebius": "nebius",
}

# DeepSeek's published prices per million tokens (USD), peak hours: input on
# a cache miss (``input``) and on a cache hit (``cache_hit``), output;
# https://api-docs.deepseek.com/quick_start/pricing, read 2026-11-19 (miss,
# output) and 2026-12-18 (hit, the others unchanged). Keyed by models.dev
# provider id and model id.
PUBLISHED_PRICES: dict[tuple[str, str], dict[str, float]] = {
    ("deepseek", "deepseek-flash"): {
        "input": 0.30,
        "cache_hit": 0.006,
        "output": 1.20,
    },
    ("deepseek", "deepseek-v4-pro"): {
        "input": 1.32,
        "cache_hit": 0.044,
        "output": 3.96,
    },
}
# Retired names a provider still accepts and serves with another model.
PRICE_ALIASES: dict[tuple[str, str], str] = {
    ("deepseek", "deepseek-v4-flash"): "deepseek-flash",
}

# Catalogue provider id → the run window preset holding its published peak
# hours; off them the provider charges half (``PRESETS[...]["off_peak_price"]``).
OFF_PEAK_PRESETS: dict[str, str] = {"deepseek": run_window.DEEPSEEK}
OFF_PEAK_FACTOR = 0.5

PRICE_UNKNOWN = "price_unknown"
PRICE_AMBIGUOUS = "price_ambiguous"
NO_MODEL = "model_unknown"


def _price_of(entry: dict[str, Any] | None) -> dict[str, float] | None:
    if not isinstance(entry, dict):
        return None
    cost_in, cost_out = entry.get("cost_input"), entry.get("cost_output")
    if not isinstance(cost_in, int | float) or not isinstance(cost_out, int | float):
        return None
    if isinstance(cost_in, bool) or isinstance(cost_out, bool):
        return None
    price = {"input": float(cost_in), "output": float(cost_out)}
    hit = entry.get("cost_cache_read")
    if isinstance(hit, int | float) and not isinstance(hit, bool) and hit >= 0:
        price["cache_hit"] = float(hit)
    return price


def _listed_price(
    providers: dict[str, Any], pid: str, mid: str
) -> tuple[dict[str, float] | None, str]:
    """*pid*'s price for *mid* and the model id it is priced as."""
    mid = PRICE_ALIASES.get((pid, mid), mid)
    published = PUBLISHED_PRICES.get((pid, mid))
    if published is not None:
        return dict(published), mid
    return _price_of(((providers.get(pid) or {}).get("models") or {}).get(mid)), mid


def price_for(
    model: str | None,
    provider: str | None = None,
    connection_provider: str | None = None,
    catalog: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """``({"input", "output", "provider", "model"[, "cache_hit"]}, None)`` or
    ``(None, reason)``."""
    name = (model or "").strip()
    if not name:
        return None, NO_MODEL
    providers = (catalog or model_catalog.catalog()).get("providers") or {}
    named = connection_provider or PROXY_PROVIDERS.get((provider or "").strip())
    candidates: list[tuple[str, str]] = []
    if named:
        candidates.append((named, name))
    prefix, slash, rest = name.partition("/")
    if slash and prefix in providers:
        candidates.append((prefix, rest))
    for pid, mid in candidates:
        price, mid = _listed_price(providers, pid, mid)
        if price is not None:
            return {**price, "provider": pid, "model": mid}, None
    if named:
        # The provider that served it is known: another's price is not its.
        return None, PRICE_UNKNOWN
    found: dict[tuple[float, float, float | None], tuple[str, dict]] = {}
    for pid in sorted(providers):
        price, _ = _listed_price(providers, pid, name)
        if price is not None:
            key = (price["input"], price["output"], price.get("cache_hit"))
            found.setdefault(key, (pid, price))
    if len(found) == 1:
        pid, price = next(iter(found.values()))
        return {**price, "provider": pid, "model": name}, None
    return None, PRICE_AMBIGUOUS if found else PRICE_UNKNOWN


def cents(
    input_tokens: int,
    output_tokens: int,
    price: dict[str, Any],
    cache_hit_tokens: int = 0,
) -> float:
    """US cents for the tokens at *price* (dollars per million), unrounded.
    *cache_hit_tokens* (part of *input_tokens*) are charged ``cache_hit`` when
    the price has one; without it they are charged the full input price."""
    hit_price = price.get("cache_hit")
    if hit_price is None or not 0 < cache_hit_tokens <= input_tokens:
        cache_hit_tokens, hit_price = 0, 0.0
    dollars = (
        (input_tokens - cache_hit_tokens) * price["input"]
        + cache_hit_tokens * hit_price
        + output_tokens * price["output"]
    ) / 1e6
    return dollars * 100


def off_peak_calendars() -> dict[str, frozenset[date]]:
    """Per provider in ``OFF_PEAK_PRESETS``, the holiday dates on which every
    hour is off-peak (its preset's calendar). Read once per report."""
    return {
        pid: run_window_setting.holidays_for({"preset": preset})
        for pid, preset in OFF_PEAK_PRESETS.items()
    }


def is_off_peak(
    provider_id: str, at: datetime | None, calendars: dict[str, frozenset[date]]
) -> bool:
    """Whether a call to *provider_id* at *at* is charged the off-peak rate.
    No time, or a provider without published off-peak hours: never."""
    preset = OFF_PEAK_PRESETS.get(provider_id)
    if preset is None or at is None:
        return False
    return run_window.is_open(
        {"preset": preset}, at, calendars.get(provider_id, frozenset())
    )


def at_time(
    price: dict[str, Any],
    at: datetime | None,
    calendars: dict[str, frozenset[date]],
) -> tuple[dict[str, Any], bool]:
    """*price* as charged for a call at *at*, and whether it was off-peak."""
    if not is_off_peak(str(price.get("provider") or ""), at, calendars):
        return price, False
    halved = {
        **price,
        "input": price["input"] * OFF_PEAK_FACTOR,
        "output": price["output"] * OFF_PEAK_FACTOR,
    }
    if price.get("cache_hit") is not None:
        halved["cache_hit"] = price["cache_hit"] * OFF_PEAK_FACTOR
    return halved, True
