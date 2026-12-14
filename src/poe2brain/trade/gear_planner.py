# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Per-item price caps with PoB2 weights re-measured after each tentative purchase.

`discover_budget_offers` samples every slot once against the original build, so its
weights cannot see that a resistance-capping helmet makes resistances on the gloves worth
nothing. This planner runs the same native discovery on a scratch copy instead: it equips
the best measured buy in each slot, re-measures the next slot's weights on that copy, and
repeats for a few rounds (coordinate ascent). Every sampled offer stays in the pool, so the
final joint search in `plan_budget_upgrades` still compares real combinations, including the
ascent's picks, under its usual attribute, Spirit, main-skill and resistance rules.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from poe2brain.models.trade import BudgetObjective, BudgetOffer
from poe2brain.pob.budget import MAX_BUDGET_COMBINATIONS, _rejection, plan_budget_upgrades
from poe2brain.pob.service import BuildService, _to_build_stats
from poe2brain.trade.stat_matcher import validate_trade_budget
from poe2brain.trade.trade2_client import Trade2Client

DEFAULT_ROUNDS = 2
MIN_GAIN = 0.5
# A finite stand-in for "no price limit": Trade2 then sorts by PoB2's weighted sum only.
UNCAPPED_EXALTED = 1_000_000.0
DiscoverFn = Callable[..., tuple[list[BudgetOffer], dict[str, Any]]]


def _metric(objective: BudgetObjective) -> str:
    return "EffectiveDPS" if objective == "dps" else "TotalEHP"


def measure_offers(
    svc: BuildService,
    slot: str,
    offers: Sequence[BudgetOffer],
    objective: BudgetObjective,
    *,
    custom_floors: bool = False,
) -> dict[str, float]:
    """Single-item gain per listing on `slot`, dropping placements the planner would reject."""
    if not offers:
        return {}
    items = [{"id": o.listing_id, "targetSlot": o.slot, "itemText": o.item_text} for o in offers]
    results = svc.bridge.call("diff_items_batch", {"slot": slot, "items": items})["results"]
    metric = _metric(objective)
    gains: dict[str, float] = {}
    for row in results:
        if not row.get("ok"):
            continue
        before, after = row["before"], row["after"]
        if _rejection(
            _to_build_stats(before), _to_build_stats(after), custom_floors=custom_floors
        ):
            continue
        gains[str(row["id"])] = float(after[metric]) - float(before[metric])
    return gains


def combo_pool(
    offers: Sequence[BudgetOffer],
    gains: dict[str, float],
    *,
    equipped: str | None,
    top: int,
) -> list[BudgetOffer]:
    """The ascent's pick first, then the best measured gains, without duplicates."""
    ranked = sorted(
        (o for o in offers if gains.get(o.listing_id, 0) > 0),
        key=lambda o: (-gains[o.listing_id], o.price_exalted or 0, o.listing_id),
    )
    chosen = [o for o in offers if o.listing_id == equipped][:1]
    for offer in ranked:
        if len(chosen) >= top:
            break
        if offer not in chosen:
            chosen.append(offer)
    return chosen


def slot_caps(
    equip_slots: Sequence[str],
    per_item_max: float | Mapping[str, float | None] | None,
) -> dict[str, float | None]:
    """Per-slot Exalted caps. A number caps every slot; a mapping caps each one (None = any)."""
    if isinstance(per_item_max, Mapping):
        caps = {str(k): (None if v is None else float(v)) for k, v in per_item_max.items()}
        slots = list(dict.fromkeys([*equip_slots, *caps]))
        caps = {s: caps.get(s) for s in slots}
    else:
        cap = None if per_item_max is None else float(per_item_max)
        caps = {s: cap for s in dict.fromkeys(equip_slots)}
    for value in caps.values():
        validate_trade_budget(value)
    return caps


def plan_per_item_upgrades(
    svc: BuildService,
    trade: Trade2Client,
    *,
    slot: str,
    equip_slots: Sequence[str],
    per_item_max: float | Mapping[str, float | None] | None,
    objective: BudgetObjective = "defence",
    league: str,
    floors: dict[str, float] | None = None,
    rounds: int = DEFAULT_ROUNDS,
    discover: DiscoverFn | None = None,
) -> dict[str, Any]:
    """Pick at most one buy per slot, each at or under its own cap (None = no price limit)."""
    if discover is None:
        from poe2brain.trade.budget_offers import discover_budget_offers as discover
    caps = slot_caps(equip_slots, per_item_max)
    limit = {s: UNCAPPED_EXALTED if c is None else c for s, c in caps.items()}
    slots = list(caps)
    if not slots:
        raise ValueError("Choose the equipment slots to plan.")
    if rounds < 1:
        raise ValueError("rounds must be at least 1")
    # Keep the final joint search within plan_budget_upgrades' combination limit.
    top = 1
    while (top + 2) ** len(slots) <= MAX_BUDGET_COMBINATIONS and top < 8:
        top += 1

    work = f"{slot}__per_item_plan"
    pools: dict[str, dict[str, BudgetOffer]] = {s: {} for s in slots}
    equipped: dict[str, str | None] = {s: None for s in slots}
    trace: list[dict[str, Any]] = []
    custom = bool(floors)
    svc.clone_slot(slot, work)
    try:
        for round_no in range(1, rounds + 1):
            changed = False
            for equip_slot in slots:
                offers, source = discover(
                    svc,
                    trade,
                    slot=work,
                    equip_slots=[equip_slot],
                    budgets=[limit[equip_slot]],
                    objective=objective,
                    league=league,
                )
                offers = [
                    o
                    for o in offers
                    if o.price_exalted is not None and o.price_exalted <= limit[equip_slot]
                ]
                for offer in offers:
                    pools[equip_slot].setdefault(offer.listing_id, offer)
                # Gains on the scratch build already include earlier tentative purchases.
                gains = measure_offers(svc, work, offers, objective, custom_floors=custom)
                best = max(gains.items(), key=lambda kv: kv[1], default=(None, 0.0))
                pick = best[0] if best[1] > MIN_GAIN else None
                if pick and pick != equipped[equip_slot]:
                    item = pools[equip_slot][pick]
                    svc.equip_item(item.item_text, target_slot=equip_slot, slot=work)
                    equipped[equip_slot] = pick
                    changed = True
                search = (source.get("searches") or [{}])[0]
                trace.append(
                    {
                        "round": round_no,
                        "equipment_slot": equip_slot,
                        "market_matches": search.get("market_matches"),
                        "weighted_url": search.get("weighted_url"),
                        "offers_sampled": len(offers),
                        "best_gain": round(best[1], 2) if best[0] else None,
                        "tentative_pick": equipped[equip_slot],
                    }
                )
            if not changed:
                break
    finally:
        try:
            svc.delete_slot(work)
        except Exception:  # noqa: BLE001 - cleanup must not hide the planning error
            pass

    # Joint search on the original build: the ascent's picks plus the best single gains.
    final_offers: list[BudgetOffer] = []
    for equip_slot in slots:
        offers = list(pools[equip_slot].values())
        gains = measure_offers(svc, slot, offers, objective, custom_floors=custom)
        final_offers.extend(combo_pool(offers, gains, equipped=equipped[equip_slot], top=top))
    report = plan_budget_upgrades(
        svc,
        slot=slot,
        offers=final_offers,
        budgets=[round(sum(limit.values()), 4)],
        objective=objective,
        floors=floors,
    )
    return {
        **report.model_dump(mode="json"),
        "offer_source": {
            "kind": "per_item_coordinate_ascent",
            "league": league,
            "per_item_max_exalted": caps,
            "rounds": trace,
            "ascent_picks": equipped,
            "offers_per_slot_in_joint_search": top,
            "method": (
                "Each round re-measures PoB2 slot weights on a scratch build that already "
                "wears the earlier tentative buys, searches Trade2 with them and equips the "
                "best measured listing. The joint search then compares the ascent's picks "
                "and the top single-item gains on the original build."
            ),
        },
    }
