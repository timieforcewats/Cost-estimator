"""
rate_provider.py
-----------------
Abstraction for where unit rates (Rs./bag, Rs./kg, Rs./sqft, etc.) come from.

Today: StaticRateProvider reads rates.json (edit that file with your real
local supplier quotes).

Tomorrow: LiveRateProvider shows the shape of an adapter that would pull
current market rates from a real data source - e.g. a commodities API for
steel/cement, or a scraper/partnership feed for regional material prices.
It is intentionally left as a documented stub: this sandbox has no network
access, so it cannot be built and tested against a real, working API here.
Wire in real credentials/endpoints and test it in your own environment.

Both providers implement the same interface, so `estimator.estimate()`
never needs to know which one is in use - that's what makes rates
"dynamically adaptable" without touching the estimation logic.
"""
from __future__ import annotations
import json
import time
from abc import ABC, abstractmethod


class RateProvider(ABC):
    currency: str = "INR"

    @abstractmethod
    def get_category(self, category_key: str) -> dict:
        """Return {material_key: {unit, consumption_coeff, coeff_basis, unit_rate}}"""
        raise NotImplementedError

    @abstractmethod
    def get_overheads(self) -> dict:
        raise NotImplementedError


class StaticRateProvider(RateProvider):
    """Loads rates + coefficients from a local JSON file (rates.json)."""

    def __init__(self, json_path: str = "rates.json"):
        with open(json_path, "r") as f:
            self._data = json.load(f)
        self.currency = self._data.get("_meta", {}).get("currency", "INR")

    def get_category(self, category_key: str) -> dict:
        return self._data.get(category_key, {})

    def get_overheads(self) -> dict:
        return self._data.get("overheads", {})

    def reload(self):
        """Call after editing rates.json to pick up new prices without restart."""
        with open(self._json_path, "r") as f:
            self._data = json.load(f)


class CachedLiveRateProvider(RateProvider):
    """
    STUB / TEMPLATE for a live market-rate adapter.

    Intended real-world behaviour:
      1. On get_category(), check an in-memory cache with a TTL (e.g. 6-24h -
         construction material prices don't move minute-to-minute).
      2. On cache miss, call out to a real rate source per material category,
         e.g.:
           - a steel/cement commodity price API for `structure`/`masonry`
           - a regional building-materials price index or supplier API for
             `finishing`, `flooring`, `doors_windows`
           - manually-maintained labour rate cards for `electrical`,
             `plumbing`, plastering labour (labour rates rarely have a clean
             public API and are usually sourced from local contractor
             surveys - keep these in the static JSON even in "live" mode)
      3. Merge live prices into a copy of the static coefficient/unit
         structure (coefficients stay static; only unit_rate is overwritten)
         so a single bad/missing API response can't corrupt quantities,
         only pricing - and can safely fall back to the static rate.
      4. Fall back to StaticRateProvider values on any API error/timeout, and
         log/flag which line items used a stale/fallback rate so the report
         can disclose it.

    This class currently just wraps StaticRateProvider and is a safe
    fallback-only implementation until a real endpoint is connected -
    replace `_fetch_live_rate()` with a real HTTP call.
    """

    def __init__(self, json_path: str = "rates.json", ttl_seconds: int = 21600):
        self._static = StaticRateProvider(json_path)
        self.currency = self._static.currency
        self._ttl = ttl_seconds
        self._cache: dict[str, tuple[float, dict]] = {}

    def _fetch_live_rate(self, category_key: str, material_key: str, fallback_rate: float) -> tuple[float, bool]:
        """
        Replace this with a real API call, e.g.:

            resp = requests.get(
                f"https://your-materials-price-api.example.com/v1/price",
                params={"material": material_key, "region": self.region},
                timeout=5,
            )
            resp.raise_for_status()
            return resp.json()["unit_rate"], True

        Returns: (unit_rate, was_live)
        """
        return fallback_rate, False  # not wired up in this sandbox — always falls back

    def get_category(self, category_key: str) -> dict:
        now = time.time()
        cache_key = category_key
        cached = self._cache.get(cache_key)
        if cached and (now - cached[0]) < self._ttl:
            return cached[1]

        base = self._static.get_category(category_key)
        merged = {}
        for material_key, spec in base.items():
            live_rate, was_live = self._fetch_live_rate(category_key, material_key, spec["unit_rate"])
            merged[material_key] = {**spec, "unit_rate": live_rate, "_live": was_live}
        self._cache[cache_key] = (now, merged)
        return merged

    def get_overheads(self) -> dict:
        return self._static.get_overheads()
