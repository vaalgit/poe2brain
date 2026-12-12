# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Exhaustive trade2 scans: collect every matching listing, then rank offline by value.

trade2 returns at most 100 ids per search and 10 items per fetch, so a 1,000-listing market
is collected by walking the price filter upward: each price-sorted search captures every
listing cheaper than its 100th result, and the next slice starts there (about one search
per 100 listings). A single price point holding 100+ listings (e.g. hundreds at 1 Exalted)
is re-queried once per stat filter, sorted descending, so its strongest items are kept.
Every call goes through the shared `GGGRateLimiter`.

Results come back as browser links that need no extra API calls: one `shortlist_url` that
lists exactly the top-ranked items (a trade2 weighted-sum stat group using the same weights,
minimum = the Nth item's score, sorted by that sum) and one `item_url` per listing (seller
account + price cap). Both carry the query in `?q=`, so they run in the player's own logged-in
browser, where weighted groups are allowed (anonymous API calls reject them as too complex).
"""

from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE, GGG_TRADE2_WEB_BASE_URL
from poe2brain.models.common import Poe2Model
from poe2brain.models.trade import TradeListing
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse

TRADE2_MAX_SEARCH_IDS = 100
DEFAULT_MAX_SEARCHES = 24
DEFAULT_MAX_LISTINGS = 1000
MIN_PRICE_SLICE_EXALTED = 0.05
MAX_OVERFLOW_SORTS = 4
DEFAULT_TARGET_LISTINGS = 300
MAX_TIGHTEN_STEPS = 10
MIN_FILL_RATIO = 0.25
TIGHTEN_PERCENTILE = 0.7
_MARKUP = re.compile(r"\[([^|\]]*\|)?([^\]]*)\]")
_NUMBER = re.compile(r"[-+]?\d+(?:\.\d+)?")
_ADDS_RANGE = re.compile(r"(\d+(?:\.\d+)?) to (\d+(?:\.\d+)?)")


class ScanSlice(Poe2Model):
    price_min: float | None
    price_max: float | None
    sort: dict[str, str]
    total: int
    returned_ids: int
    trade_url: str


class RankedListing(Poe2Model):
    rank: int
    score: float
    score_per_exalted: float | None
    matched: dict[str, float] = Field(default_factory=dict)
    on_value_frontier: bool = False
    trade_url: str
    item_url: str | None = None
    listing: TradeListing


class TightenStep(Poe2Model):
    weight_key: str
    stat_id: str
    min_value: float
    matches_before: int
    matches_after: int
    applied: bool


class TradeScanReport(Poe2Model):
    league: str
    original_market_matches: int = 0
    tightened: list[TightenStep] = Field(default_factory=list)
    market_matches: int
    listings_scanned: int
    complete: bool
    coverage_note: str
    weights: dict[str, float]
    searches_used: int
    slices: list[ScanSlice] = Field(default_factory=list)
    ranked: list[RankedListing] = Field(default_factory=list)
    value_frontier: list[RankedListing] = Field(default_factory=list)
    shortlist_url: str | None = None
    shortlist_note: str = ""


def mod_value(line: str) -> float:
    """Numeric magnitude of a mod line; 'Adds X to Y' uses the average."""
    if m := _ADDS_RANGE.search(line):
        return (float(m.group(1)) + float(m.group(2))) / 2
    if m := _NUMBER.search(line):
        return abs(float(m.group()))
    return 1.0


def score_listing(
    listing: TradeListing, weights: Mapping[str, float]
) -> tuple[float, dict[str, float]]:
    """Score = sum(weight * value) over mod lines containing each weight key (case-insensitive)."""
    matched: dict[str, float] = {}
    lines = [line.lower() for line in listing.mod_lines]
    for key in weights:
        needle = key.lower()
        hit = next((line for line in lines if needle in line), None)
        if hit is not None:
            matched[key] = mod_value(hit)
    score = sum(weights[k] * v for k, v in matched.items())
    return round(score, 3), matched


def _with_price(payload: Mapping[str, Any], lo: float | None, hi: float | None) -> dict[str, Any]:
    body = copy.deepcopy(dict(payload))
    query = body.setdefault("query", {})
    price: dict[str, Any] = {}
    if lo is not None:
        price["min"] = lo
    if hi is not None:
        price["max"] = hi
    trade = query.setdefault("filters", {}).setdefault("trade_filters", {"filters": {}})
    trade.setdefault("filters", {})
    if price:
        trade["filters"]["price"] = price
    else:
        trade["filters"].pop("price", None)
    return body


def _price_bounds(payload: Mapping[str, Any]) -> tuple[float | None, float | None]:
    price = (
        payload.get("query", {})
        .get("filters", {})
        .get("trade_filters", {})
        .get("filters", {})
        .get("price", {})
    )
    if price.get("option") not in (None, "exalted"):
        raise ValueError("Exhaustive scans need an Exalted-equivalent price filter.")
    return price.get("min"), price.get("max")


def _stat_sort_keys(payload: Mapping[str, Any]) -> list[str]:
    """Trade2 stat ids in the query whose sort can surface the top of an overflowing slice."""
    keys: list[str] = []
    for group in payload.get("query", {}).get("stats", []):
        for flt in group.get("filters", []):
            sid = flt.get("id")
            if sid and f"stat.{sid}" not in keys:
                keys.append(f"stat.{sid}")
    return keys[:MAX_OVERFLOW_SORTS]


def _sample_stat_values(
    raw_items: Sequence[Mapping[str, Any]], weights: Mapping[str, float]
) -> dict[str, tuple[str, list[float]]]:
    """Map each weight key to its dominant trade2 stat id and the values seen in the sample.

    The id comes from the listing's own mod `hash`, so 'Allies ... Attack Speed' can never be
    confused with the player's Attack Speed. Keys spread across several ids (e.g. added
    Fire/Cold/Lightning) are skipped: one threshold would not mean the same thing for each.
    """
    out: dict[str, tuple[str, list[float]]] = {}
    for key in weights:
        needle = key.lower()
        by_hash: dict[str, list[float]] = {}
        for raw in raw_items:
            for mod in (raw.get("item") or {}).get("explicitMods") or []:
                if not isinstance(mod, Mapping) or not mod.get("hash"):
                    continue
                text = _MARKUP.sub(r"\2", str(mod.get("description") or ""))
                if needle in text.lower():
                    stat_id = str(mod["hash"]).removeprefix("stat.")
                    by_hash.setdefault(stat_id, []).append(mod_value(text))
        if not by_hash:
            continue
        stat_id, values = max(by_hash.items(), key=lambda kv: len(kv[1]))
        if len(values) >= 0.8 * sum(len(v) for v in by_hash.values()):
            out[key] = (stat_id, sorted(values))
    return out


def _current_min(payload: Mapping[str, Any], stat_id: str) -> float | None:
    for group in payload.get("query", {}).get("stats", []):
        for flt in group.get("filters", []):
            if flt.get("id") == stat_id:
                return (flt.get("value") or {}).get("min")
    return None


def _with_stat_min(payload: Mapping[str, Any], stat_id: str, minimum: float) -> dict[str, Any]:
    body = copy.deepcopy(dict(payload))
    stats = body.setdefault("query", {}).setdefault("stats", [])
    for group in stats:
        for flt in group.get("filters", []):
            if flt.get("id") == stat_id:
                flt.setdefault("value", {})["min"] = minimum
                return body
    and_group = next((g for g in stats if g.get("type") == "and"), None)
    if and_group is None:
        and_group = {"type": "and", "filters": []}
        stats.append(and_group)
    and_group["filters"].append({"id": stat_id, "value": {"min": minimum}})
    return body


def _candidate_thresholds(values: Sequence[float], current: float | None) -> list[float]:
    """Distinct sample values strictly above the current minimum, ascending."""
    return sorted({round(v, 2) for v in values if current is None or v > current})


def _start_index(candidates: Sequence[float], values: Sequence[float]) -> int:
    """Begin at the sample's upper percentile so one step trims the market meaningfully."""
    pct = values[min(len(values) - 1, int(len(values) * TIGHTEN_PERCENTILE))]
    return max(0, next((i for i, v in enumerate(candidates) if v >= pct), len(candidates) - 1))


def tighten_to_target(
    client: Trade2Client,
    payload: Mapping[str, Any],
    *,
    weights: Mapping[str, float],
    league: str,
    securable_only: bool,
    target: int,
    max_steps: int = MAX_TIGHTEN_STEPS,
) -> tuple[dict[str, Any], int, int, list[TightenStep], int]:
    """Raise mod minimums until the market fits `target` listings, without overshooting.

    Stats are tightened in order of typical contribution (weight x median sampled value).
    Each step starts at the sample's upper percentile; if that leaves fewer than
    `MIN_FILL_RATIO * target` listings it backs off to the next lower sampled value, so one
    step never wipes out strong items that sit just under an aggressive threshold. A stat
    that is too strict even at its loosest value (often because many good items lack the
    mod entirely) is skipped in favour of the next stat; only if nothing else works is the
    least aggressive of those cuts applied. Returns
    (payload, original_total, final_total, steps, searches_used).
    """
    body = copy.deepcopy(dict(payload))
    if target <= 0:
        return body, 0, 0, [], 0
    res = client.search(body, league=league, securable_only=securable_only, sort={"price": "asc"})
    searches, original = 1, res.total
    total = res.total
    steps: list[TightenStep] = []
    if total <= target or not res.result:
        return body, original, total, steps, searches
    sample = client.fetch(res.result, query_id=res.id)
    stats = _sample_stat_values(sample, weights)

    def contribution(key: str) -> float:
        values = stats[key][1]
        return weights[key] * values[len(values) // 2]

    order = sorted((k for k in stats if weights[k] > 0), key=lambda k: -contribution(k))
    floor_fill = max(1, int(target * MIN_FILL_RATIO))
    exhausted: set[str] = set()
    # Best "too strict" option per round: used only if no other stat can shrink the market.
    fallback: tuple[dict[str, Any], int, int] | None = None
    while total > target and len(steps) < max_steps and len(exhausted) < len(order):
        for key in order:
            if total <= target or len(steps) >= max_steps:
                break
            if key in exhausted:
                continue
            stat_id, values = stats[key]
            candidates = _candidate_thresholds(values, _current_min(body, stat_id))
            if not candidates:
                exhausted.add(key)
                continue
            i = _start_index(candidates, values)
            accepted = False
            while i >= 0 and len(steps) < max_steps:
                trial = _with_stat_min(body, stat_id, candidates[i])
                r = client.search(
                    trial, league=league, securable_only=securable_only, sort={"price": "asc"}
                )
                searches += 1
                too_strict = r.total == 0 or r.total < floor_fill
                steps.append(
                    TightenStep(
                        weight_key=key,
                        stat_id=stat_id,
                        min_value=candidates[i],
                        matches_before=total,
                        matches_after=r.total,
                        applied=not too_strict,
                    )
                )
                if not too_strict:
                    body, total, accepted = trial, r.total, True
                    break
                if r.total > 0 and (fallback is None or r.total > fallback[1]):
                    fallback = (trial, r.total, len(steps) - 1)
                i -= 1
            if accepted:
                fallback = None
            else:
                exhausted.add(key)
    if total > target and fallback is not None:
        # Nothing narrowed the market gently enough: take the least aggressive cut seen.
        body, total, step_index = fallback
        steps[step_index] = steps[step_index].model_copy(update={"applied": True})
    return body, original, total, steps, searches


def build_query_url(payload: Mapping[str, Any], *, league: str, securable_only: bool) -> str:
    """Browser link that runs `payload` itself (`?q=`), with no API search behind it."""
    body = copy.deepcopy(dict(payload))
    query = body.setdefault("query", {})
    query["status"] = {"option": "securable" if securable_only else "available"}
    body.setdefault("sort", {"price": "asc"})
    text = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    return f"{GGG_TRADE2_WEB_BASE_URL}/{quote(league, safe='')}?q={quote(text, safe='')}"


def _item_payload(payload: Mapping[str, Any], row: TradeListing) -> dict[str, Any]:
    """The scan query narrowed to one seller at (or just above) this listing's price."""
    body = _with_price(payload, None, round(row.price_exalted * 1.05 + 0.01, 2))
    trade = body["query"]["filters"]["trade_filters"]["filters"]
    if row.account_name:
        trade["account"] = {"input": row.account_name}
    body["sort"] = {"price": "asc"}
    return body


def _shortlist_payload(
    payload: Mapping[str, Any],
    picks: Sequence[TradeListing],
    stat_ids: Mapping[str, str],
    weights: Mapping[str, float],
) -> tuple[dict[str, Any] | None, str]:
    """Weighted-sum query whose results are the picks: same weights, min = weakest pick."""
    used = {key: sid for key, sid in stat_ids.items() if weights.get(key)}
    if not picks or not used:
        return None, "No ranking weight maps to a single trade2 stat, so no shortlist link."

    def linked_score(row: TradeListing) -> float:
        return sum(weights[key] * score_listing(row, {key: 1})[1].get(key, 0.0) for key in used)

    floor = min(linked_score(row) for row in picks)
    body = _with_price(
        payload, None, round(max(row.price_exalted for row in picks) * 1.05 + 0.01, 2)
    )
    stats = body["query"].setdefault("stats", [])
    stats.append(
        {
            "type": "weight",
            "value": {"min": math.floor(floor * 100) / 100},
            "filters": [
                {"id": sid, "value": {"weight": weights[key]}} for key, sid in used.items()
            ],
        }
    )
    body["sort"] = {f"statgroup.{len(stats) - 1}": "desc"}
    skipped = [key for key in weights if weights[key] and key not in used]
    note = f"Shortlist of the top {len(picks)}, sorted by weighted sum."
    if skipped:
        note += f" Not in the link's weighting (no single stat id): {', '.join(skipped)}."
    note += " Listings the scan sampled out may also appear if they score as high."
    return body, note


def scan_trade_market(
    client: Trade2Client,
    payload: Mapping[str, Any],
    *,
    weights: Mapping[str, float],
    league: str = DEFAULT_LEAGUE,
    securable_only: bool = True,
    max_searches: int = DEFAULT_MAX_SEARCHES,
    max_listings: int = DEFAULT_MAX_LISTINGS,
    limit: int = 20,
    target_listings: int = DEFAULT_TARGET_LISTINGS,
) -> TradeScanReport:
    """Collect every listing matching `payload` (walking price) and rank by weighted mods.

    When the market exceeds `target_listings` (0 disables), mod minimums are first raised in
    weight order until it fits, so a cheap early-game search over thousands of listings turns
    into a focused scan of the ones that matter for the build.
    """
    if not weights:
        raise ValueError("Provide at least one ranking weight, e.g. {'Level of all Minion': 30}.")
    if max_searches < 1 or max_listings < 1:
        raise ValueError("max_searches and max_listings must be positive.")
    lo0, hi0 = _price_bounds(payload)
    payload, original_total, _, tightened, searches = tighten_to_target(
        client,
        payload,
        weights=weights,
        league=league,
        securable_only=securable_only,
        target=target_listings,
    )
    ids: dict[str, tuple[str, str]] = {}
    slices: list[ScanSlice] = []
    market_total: int | None = None
    complete = True

    def run(lo: float | None, hi: float | None, sort: dict[str, str]) -> TradeSearchResponse:
        nonlocal searches
        res = client.search(
            _with_price(payload, lo, hi), league=league, securable_only=securable_only, sort=sort
        )
        searches += 1
        for item_id in res.result:
            ids.setdefault(item_id, (res.id, res.trade_url))
        slices.append(
            ScanSlice(
                price_min=lo,
                price_max=hi,
                sort=sort,
                total=res.total,
                returned_ids=len(res.result),
                trade_url=res.trade_url,
            )
        )
        return res

    def price_of(item_id: str, query_id: str) -> float | None:
        rows = client.parse_listings(client.fetch([item_id], query_id=query_id), league=league)
        return rows[0].price_exalted if rows else None

    # Walk the price axis upward: each search returns the 100 cheapest ids, so every listing
    # cheaper than the 100th price is captured and the next slice starts just below it.
    lo = lo0
    while hi0 is None or lo is None or lo <= hi0:
        if searches >= max_searches or len(ids) >= max_listings:
            complete = False
            break
        res = run(lo, hi0, {"price": "asc"})
        if market_total is None:
            market_total = res.total
        if res.total <= TRADE2_MAX_SEARCH_IDS or not res.result:
            break
        p = price_of(res.result[-1], res.id)
        if p is None:
            complete = False
            break
        floor = lo or 0.0
        # GGG converts non-Exalted prices with its own rates, so slice edges keep a margin.
        margin = max(MIN_PRICE_SLICE_EXALTED / 5, p * 0.02)
        if p - margin > floor:
            lo = round(p - margin, 3)
            continue
        # 100+ listings share one price point: pull the top of each ranking stat instead.
        complete = False
        for key in _stat_sort_keys(payload):
            if searches >= max_searches:
                break
            run(lo, round(p + margin, 3), {key: "desc"})
        lo = round(p + margin + 0.001, 3)

    by_query: dict[str, list[str]] = {}
    for item_id, (qid, _) in ids.items():
        by_query.setdefault(qid, []).append(item_id)
    url_by_id = {item_id: url for item_id, (_, url) in ids.items()}
    raw: list[dict[str, Any]] = []
    for qid, chunk in by_query.items():
        raw.extend(client.fetch(chunk[:max_listings], query_id=qid))
    listings = client.parse_listings(raw, league=league)
    stat_ids = {key: sid for key, (sid, _) in _sample_stat_values(raw, weights).items()}
    if securable_only:
        listings = [row for row in listings if row.is_instant_buyout]

    scored = []
    for row in listings:
        score, matched = score_listing(row, weights)
        per_ex = round(score / row.price_exalted, 3) if row.price_exalted > 0 else None
        scored.append((score, per_ex, matched, row))
    scored.sort(key=lambda s: (-s[0], s[3].price_exalted, s[3].listing_id))

    # Value frontier: listings no cheaper-or-equal listing beats on score.
    frontier_ids: set[str] = set()
    best = float("-inf")
    for score, _, _, row in sorted(scored, key=lambda s: (s[3].price_exalted, -s[0])):
        if score > best:
            frontier_ids.add(row.listing_id)
            best = score

    ranked = [
        RankedListing(
            rank=i,
            score=score,
            score_per_exalted=per_ex,
            matched=matched,
            on_value_frontier=row.listing_id in frontier_ids,
            trade_url=url_by_id.get(row.listing_id, ""),
            item_url=build_query_url(
                _item_payload(payload, row), league=league, securable_only=securable_only
            ),
            listing=row,
        )
        for i, (score, per_ex, matched, row) in enumerate(scored, 1)
    ]
    shortlist, shortlist_note = _shortlist_payload(
        payload, [r.listing for r in ranked[:limit]], stat_ids, weights
    )
    frontier = sorted(
        (r for r in ranked if r.on_value_frontier), key=lambda r: r.listing.price_exalted
    )
    note = (
        f"Scanned {len(listings)} of {market_total or 0} listings in {searches} searches."
        if complete
        else (
            f"Scanned {len(listings)} of {market_total or 0} listings in {searches} searches; "
            "some single-price slices exceeded 100 ids, so their top items per ranking stat "
            "were sampled. Narrow filters or raise max_searches for full coverage."
        )
    )
    return TradeScanReport(
        league=league,
        original_market_matches=original_total or (market_total or 0),
        tightened=tightened,
        market_matches=market_total or 0,
        listings_scanned=len(listings),
        complete=complete,
        coverage_note=note,
        weights=dict(weights),
        searches_used=searches,
        slices=slices,
        ranked=ranked[:limit],
        value_frontier=frontier,
        shortlist_url=(
            build_query_url(shortlist, league=league, securable_only=securable_only)
            if shortlist
            else None
        ),
        shortlist_note=shortlist_note,
    )


def parse_weight_args(items: Sequence[str] | Mapping[str, float] | None) -> dict[str, float]:
    """Accept {'text': w} or ['text=w', ...] for CLI parity."""
    if items is None:
        return {}
    if isinstance(items, Mapping):
        return {str(k): float(v) for k, v in items.items()}
    out: dict[str, float] = {}
    for raw in items:
        key, sep, val = raw.rpartition("=")
        if not sep or not key.strip():
            raise ValueError(f"Weight must look like 'Level of all Minion Skills=30': {raw!r}")
        out[key.strip()] = float(val)
    return out
