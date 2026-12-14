# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from fractions import Fraction
from itertools import combinations, islice, product, zip_longest
from math import prod
from typing import Any

from poe2brain.config import CN_MARKET_URL
from poe2brain.pob.budget import (
    MAX_BUDGET_COMBINATIONS,
    MAX_BUDGET_SLOTS,
    BudgetObjective,
    BudgetOffer,
    _assignments,
    _rejection,
)
from poe2brain.pob.optimizer import build_trade2_weighted_filter
from poe2brain.pob.service import BuildService, _to_build_stats
from poe2brain.trade.stat_matcher import validate_trade_budget
from poe2brain.trade.trade2_client import TRADE2_MAX_FETCH_BATCH, Trade2Client
from poe2brain.trade.upgrade_queries import (
    compare_unfinished_upgrades,
    search_upgrade_listings,
    targeted_upgrade_queries,
)

CN_PLAN_HINT = (
    f"请在国服市集 {CN_MARKET_URL} 获取装备与崇高价格，"
    "然后用 poe2 trade plan --offers 或 poe2_plan_upgrades 的 offers 在本地计算。"
)


def _over_combination_limit(groups: list[list[BudgetOffer]], budget: Fraction) -> bool:
    if prod(len(group) + 1 for group in groups) <= MAX_BUDGET_COMBINATIONS + 1:
        return False
    affordable = _assignments(groups, budget)
    return next(islice(affordable, MAX_BUDGET_COMBINATIONS, None), None) is not None


def _headroom(stats: dict[str, Any]) -> tuple[float, ...]:
    return (
        *(
            stats[f"{element}Resist"] + stats[f"{element}ResistOverCap"]
            for element in ("Fire", "Cold", "Lightning", "Chaos")
        ),
        *(stats[attr] - stats[f"Req{attr}"] for attr in ("Str", "Dex", "Int")),
        stats["SpiritUnreserved"],
    )


def _shortlist(
    svc: BuildService,
    slot: str,
    groups: list[list[BudgetOffer]],
    budgets: Sequence[float],
    objective: BudgetObjective,
) -> list[list[BudgetOffer]]:
    metric = "EffectiveDPS" if objective == "dps" else "TotalEHP"
    gains: dict[tuple[int, str], float] = {}
    individually_valid: set[tuple[int, str]] = set()
    margin_deltas: dict[tuple[int, str], tuple[float, ...]] = {}
    baseline_margins: tuple[float, ...] = ()
    for index, group in enumerate(groups):
        items = [{"id": o.listing_id, "targetSlot": o.slot, "itemText": o.item_text} for o in group]
        if not items:
            continue
        results = svc.bridge.call("diff_items_batch", {"slot": slot, "items": items})["results"]
        for result in results:
            if not result["ok"]:
                continue
            key = (index, result["id"])
            before, after = result["before"], result["after"]
            gains[key] = after[metric] - before[metric]
            margins = _headroom(before)
            if not baseline_margins:
                baseline_margins = (
                    *(
                        before[f"{element}ResistOverCap"]
                        for element in ("Fire", "Cold", "Lightning", "Chaos")
                    ),
                    *(max(0, m) for m in margins[4:]),
                )
            margin_deltas[key] = tuple(
                a - b for a, b in zip(_headroom(after), margins, strict=True)
            )
            if _rejection(_to_build_stats(before), _to_build_stats(after)) is None:
                individually_valid.add(key)

    by_key = {(index, o.listing_id): o for index, group in enumerate(groups) for o in group}
    prices = {key: Fraction(str(offer.price_exalted)) for key, offer in by_key.items()}
    slot_keys = [
        [(i, o.listing_id) for o in group if (i, o.listing_id) in gains]
        for i, group in enumerate(groups)
    ]
    ranked = [sorted(keys, key=lambda k: (-gains[k], prices[k])) for keys in slot_keys]
    caps = sorted({Fraction(str(budget)) for budget in budgets})
    ceiling = caps[-1]
    pairs = []
    for left, right in combinations(slot_keys, 2):
        for a, b in product(left, right):
            cost = prices[a] + prices[b]
            if a[1] == b[1] or cost > ceiling:
                continue
            # Preserve potential repairs of resistance, attribute or Spirit losses for joint PoB2.
            if all(
                base + da + db >= 0
                for base, da, db in zip(
                    baseline_margins, margin_deltas[a], margin_deltas[b], strict=True
                )
            ):
                pairs.append((gains[a] + gains[b], cost, a, b))
    pairs.sort(key=lambda p: (-p[0], p[1]))

    priorities: list[list[tuple[int, str]]] = [[] for _ in groups]
    for cap in [ceiling, *caps[:-1]]:
        for index, keys in enumerate(ranked):
            winner = next(
                (k for k in keys if k in individually_valid and gains[k] > 0 and prices[k] <= cap),
                None,
            )
            if winner:
                priorities[index].append(winner)
        pair = next((p for p in pairs if p[0] > 0 and p[1] <= cap), None)
        if pair:
            for k in pair[2:]:
                priorities[k[0]].append(k)
    for index, keys in enumerate(ranked):
        by_value = sorted(keys, key=lambda k: -gains[k] / float(prices[k]))
        for by_gain, per_exalted in zip(keys, by_value, strict=True):
            priorities[index].extend((by_gain, per_exalted))
        priorities[index] = list(dict.fromkeys(priorities[index]))

    selected: list[list[BudgetOffer]] = [[] for _ in groups]
    for layer in zip_longest(*priorities):
        for key in layer:
            if key is None:
                continue
            group = selected[key[0]]
            group.append(by_key[key])
            if _over_combination_limit(selected, ceiling):
                group.pop()
    return selected


def pin_exalted_price(
    query: dict[str, Any], trade: Trade2Client, league: str
) -> dict[str, Any] | None:
    """Make an Exalted cap mean Exalted on Trade2, and cover Divine listings above 1 Divine.

    Trade2 does not read a price filter without ``option`` as Exalted-equivalent: a
    ``max: 1`` search returns 1 Chaos and 1 Chance listings worth several Exalted, so
    every result fails the Exalted cap afterwards. ``option: exalted`` returns only
    listings priced in Exalted, so a cap of at least 1 Divine also gets a Divine query.
    Mutates ``query`` in place, so later deep copies (targeted queries) inherit the pin.
    """
    price = query.get("query", {}).get("filters", {}).get("trade_filters", {})
    price = price.get("filters", {}).get("price")
    if not price or price.get("option") is not None or price.get("max") is None:
        return None
    cap = float(price["max"])
    price["option"] = "exalted"
    try:
        rates, _ = trade._resolve_currency_rates(league)
        divine = float(rates.get("divine") or 0)
    except Exception:  # noqa: BLE001 - fakes and offline clients have no rates
        divine = 0.0
    if divine <= 0 or cap < divine:
        return None
    other = deepcopy(query)
    other_price = other["query"]["filters"]["trade_filters"]["filters"]["price"]
    other_price.update(option="divine", max=round(cap / divine, 2))
    return other


def discover_budget_offers(
    svc: BuildService,
    trade: Trade2Client,
    *,
    slot: str,
    equip_slots: Sequence[str] | None,
    budgets: Sequence[float],
    objective: BudgetObjective,
    league: str,
    include_unfinished: bool = False,
) -> tuple[list[BudgetOffer], dict[str, Any]]:
    from poe2brain.pob.slots import ARMOUR_SLOTS, JEWELLERY_SLOTS, WEAPON_SLOTS

    automatic = equip_slots is None
    if automatic:
        equipped = {item["slot"] for item in svc.inspect_build(slot)["items"]}
        slots = [s for s in (*WEAPON_SLOTS[1], *ARMOUR_SLOTS, *JEWELLERY_SLOTS) if s in equipped]
    else:
        slots = list(dict.fromkeys(equip_slots))

    if not 1 <= len(slots) <= MAX_BUDGET_SLOTS:
        raise ValueError(f"Choose 1 to {MAX_BUDGET_SLOTS} equipment slots for live discovery.")
    if not budgets:
        raise ValueError("Provide at least one budget in Exalted.")
    for budget in budgets:
        validate_trade_budget(budget)
    max_price = max(budgets)
    level = svc.get_stats(slot).level
    groups: list[list[BudgetOffer]] = []
    searches = []
    for equip_slot in slots:
        # Automated unauthenticated Trade2 broad searches must use GGG-accepted count queries
        # (matching `find_live_slot_upgrades`), while `pob weights` exposes `"type": "weight"`.
        prev_unauth_flag = getattr(svc, "_in_live_slot_upgrades", False)
        if hasattr(svc, "_in_live_slot_upgrades"):
            svc._in_live_slot_upgrades = True
        try:
            weights = svc.compute_slot_trade_weights(
                equip_slot,
                build_slot=slot,
                metric="FullDPS" if objective == "dps" else "TotalEHP",
                league=league,
                max_price_exalted=max_price,
                securable_only=True,
            )
        finally:
            if hasattr(svc, "_in_live_slot_upgrades"):
                svc._in_live_slot_upgrades = prev_unauth_flag
        query = weights.trade2_weighted_filter
        if not query:
            raise ValueError(f"PoB2 could not generate a trade query for {equip_slot!r}.")
        requirements = query["query"]["filters"].setdefault("req_filters", {"filters": {}})
        requirements["filters"]["lvl"] = {"max": level}
        divine_query = pin_exalted_price(query, trade, league)
        # A build-wide scan gets one sample per slot. Reserve multiple price
        # sorts and targeted searches for an explicit shortlist.
        queries = [("broad", query)]
        if divine_query is not None:
            queries.append(("broad_divine", divine_query))
        if not automatic or include_unfinished:
            floors = (
                svc.slot_resistance_floors(equip_slot, build_slot=slot) if len(slots) == 1 else {}
            )
            queries.extend(targeted_upgrade_queries(weights, resistance_floors=floors))
        pages, url_by_id, listings, fetched = search_upgrade_listings(
            trade,
            queries,
            league=league,
            securable_only=True,
            both_price_ends=not automatic,
        )
        broad = pages[0][2]
        eligible = sorted(
            (
                row
                for row in listings
                if row.is_instant_buyout
                and 0 < row.price_exalted <= max_price
                and not row.corrupted
                and (row.required_level is None or row.required_level <= level)
                and row.listing_id in url_by_id
                and row.pob_item_text
            ),
            key=lambda row: (row.price_exalted, row.listing_id),
        )
        offers = []
        for item in eligible:
            offers.append(
                BudgetOffer(
                    slot=equip_slot,
                    listing_id=item.listing_id,
                    label=" ".join(filter(None, (item.item_name, item.base_type))),
                    price_exalted=item.price_exalted,
                    price_amount=item.price_amount,
                    price_currency=item.price_currency,
                    item_text=item.pob_item_text,
                    required_level=item.required_level,
                    gold_fee=item.fee,
                    trade_url=url_by_id[item.listing_id],
                )
            )
        groups.append(offers)
        searches.append(
            {
                "slot": equip_slot,
                "weighted_url": build_trade2_weighted_filter(weights, league=league).get(
                    "trade_url"
                ),
                "market_matches": broad.total,
                "market_matches_inexact": broad.inexact,
                "queries": [
                    {
                        "strategy": strategy,
                        "price_sort": direction.get("price"),
                        "sort": direction,
                        "market_matches": page.total,
                        "query_id": page.id,
                        "trade_url": page.trade_url,
                        "returned_ids": len(page.result),
                    }
                    for strategy, direction, page in pages
                ],
                "listings_fetched": fetched,
                "eligible_buyouts": len(eligible),
            }
        )
        if include_unfinished:
            searches[-1]["unfinished"] = compare_unfinished_upgrades(
                trade,
                queries[-1],
                pages[-1][2].trade_url,
                [row for row in eligible if row.listing_id in pages[-1][2].result],
                league=league,
                securable_only=True,
                max_price=max_price,
                level=level,
            )
    pruned = _over_combination_limit(groups, Fraction(str(max_price)))
    if pruned:
        groups = _shortlist(svc, slot, groups, budgets, objective)
    for search, group in zip(searches, groups, strict=True):
        search["offers_sampled"] = len(group)
    offers = [offer for group in groups for offer in group]
    max_sample = (1 if automatic and not include_unfinished else 3) * TRADE2_MAX_FETCH_BATCH
    return offers, {
        "kind": "international_trade2",
        "league": league,
        "max_price_exalted": max_price,
        "character_level": level,
        "max_listings_fetched_per_slot": max_sample,
        "max_offers_per_slot": max_sample,
        "shortlisted_for_combination_limit": pruned,
        "sampling": (
            "One public Trade2 sample per equipped slot. Select slots for deeper searches."
            if automatic
            else "Top rolls, a price sample on truncated markets and buyouts matching "
            "PoB2's targeted affixes. Oversized pools are shortlisted by native single-item "
            "comparisons before complete gear combinations are measured."
        ),
        "searches": searches,
        "offers": [offer.model_dump(mode="json") for offer in offers],
    }
