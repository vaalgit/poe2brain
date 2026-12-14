# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.config import DEFAULT_LEAGUE, normalize_league_name, require_international
from poe2brain.knowledge.zh_aliases import require_text_for_socket_query
from poe2brain.mcp import common
from poe2brain.models.trade import BudgetObjective, BudgetOffer

if TYPE_CHECKING:
    from poe2brain.pob import LiveSlotUpgradeReport


def __getattr__(name: str) -> Any:
    if name == "split_multi_item_clipboard_dump":
        from poe2brain.trade.item_parser import split_multi_item_clipboard_dump

        return split_multi_item_clipboard_dump
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def execute_find_upgrades(
    *,
    equip_slot: str,
    max_exalted: float | None = 50.0,
    min_spirit: int = 0,
    securable_only: bool = True,
    slot: str = "main",
    build_source: str | None = None,
    objective: str = "FullDPS",
    stat_filters: list[str] | None = None,
    no_pob: bool = False,
    normalize_craft_topoff: bool = True,
    include_unfinished: bool = False,
    limit: int = 10,
    league: str = DEFAULT_LEAGUE,
    unique_name: str | None = None,
    max_level: int | None = None,
    max_str: int | None = None,
    max_dex: int | None = None,
    max_int: int | None = None,
    open_trade_page: bool = False,
    rank_weights: Mapping[str, float] | Sequence[str] | None = None,
    max_searches: int | None = None,
    target_listings: int | None = None,
) -> dict[str, Any]:
    require_international("Live trade upgrades")
    from poe2brain.trade.scan import parse_weight_args

    weights = parse_weight_args(rank_weights)
    wearable_filters: dict[str, Any] = {
        "unique_name": unique_name,
        "max_required_level": max_level,
        "max_required_str": max_str,
        "max_required_dex": max_dex,
        "max_required_int": max_int,
    }
    # A named Unique or explicit requirement caps describe a direct shopping search, which
    # PoB2's weighted slot query cannot express, so route straight to trade2. Ranking weights
    # request an exhaustive market scan, which also stays trade-only.
    direct_search = bool(weights) or any(v is not None for v in wearable_filters.values())
    svc = common.get_build_service()
    if build_source:
        svc.load_build(build_source, slot=slot)
        common.save_pob_slot_snapshot(svc, slot, new_build=True)

    has_build = (
        (not no_pob)
        and not direct_search
        and common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=False)
    )

    if has_build:
        metric = common.normalize_pob_objective(objective)
        report: LiveSlotUpgradeReport = svc.find_live_slot_upgrades(
            equip_slot,
            build_slot=slot,
            metric=metric,
            league=league,
            max_price_exalted=max_exalted,
            min_spirit=min_spirit,
            stat_filters=stat_filters,
            securable_only=securable_only,
            candidate_limit=limit,
            normalize_craft_topoff=normalize_craft_topoff,
            include_unfinished=include_unfinished,
        )
        return _with_trade_page(report.model_dump(mode="json"), open_trade_page)

    target = None
    if include_unfinished:
        from poe2brain.trade.stat_matcher import build_natural_trade_query

        if not stat_filters:
            raise ValueError("Supply target stats or load a PoB2 build for unfinished upgrades.")
        target = build_natural_trade_query(
            category=equip_slot,
            stat_constraints=stat_filters,
            max_price_exalted=max_exalted,
            min_spirit_prop=min_spirit or None,
            status="securable" if securable_only else "available",
        )
    advisor = common.get_trade_advisor()
    if weights:
        scan = advisor.scan_trade_candidates(
            weights=weights,
            league=league,
            securable_only=securable_only,
            max_searches=max_searches,
            limit=limit,
            target_listings=target_listings,
            slot_or_category=equip_slot,
            stat_filters_or_weights=stat_filters or None,
            max_price_exalted=max_exalted,
            min_spirit=min_spirit if min_spirit > 0 else None,
            **wearable_filters,
        )
        out = scan.model_dump(mode="json")
        out["mode"] = "market_scan"
        out["equipment_slot"] = equip_slot
        out["trade_url"] = scan.shortlist_url or (
            scan.ranked[0].trade_url if scan.ranked else None
        )
        if securable_only:
            out["buyout_steps"] = list(INSTANT_BUYOUT_STEPS)
        return _with_trade_page(out, open_trade_page)

    pc_res = advisor.find_trade_candidates(
        league=league,
        slot_or_category=equip_slot,
        stat_filters_or_weights=target or stat_filters or None,
        max_price_exalted=max_exalted,
        min_spirit=min_spirit if min_spirit > 0 else None,
        securable_only=securable_only,
        limit=limit,
        **wearable_filters,
    )
    out = pc_res.model_dump(mode="json")
    if target is not None:
        from poe2brain.trade.upgrade_queries import compare_unfinished_upgrades

        out["unfinished"] = compare_unfinished_upgrades(
            common.get_trade2_client(),
            ("requested_affixes", target),
            pc_res.trade_url,
            pc_res.listings,
            league=league,
            securable_only=securable_only,
            max_price=max_exalted,
            level=None,
        )
    out["mode"] = "trade_only"
    out["equipment_slot"] = equip_slot
    if securable_only:
        out["buyout_steps"] = list(INSTANT_BUYOUT_STEPS)
    return _with_trade_page(out, open_trade_page)


REQ_KEYS = ("level", "str", "dex", "int")


# The final click stays manual: GGG's hideout travel needs the player's signed-in trade
# session, and poe2brain never automates purchases or stores session cookies.
INSTANT_BUYOUT_STEPS: tuple[str, ...] = (
    "Be in game (town or hideout) on the same account.",
    "Open trade_url in a browser signed in to pathofexile.com.",
    "Click 'Travel to Hideout' on the chosen listing; the game teleports you to the seller.",
    "Click the seller's Merchant NPC, verify the mods, and buy: item price plus the Gold fee.",
)


def _with_trade_page(out: dict[str, Any], open_trade_page: bool) -> dict[str, Any]:
    url = out.get("trade_url")
    if open_trade_page and url:
        from poe2brain.http import open_browser_handoff

        out["browser_opened"] = open_browser_handoff(url)
    return out


def _resolve_plan_budgets_exalted(
    budgets: Sequence[float | str] | float | str, *, league: str
) -> list[float]:
    raw_items = [budgets] if isinstance(budgets, (int, float, str)) else list(budgets)
    if not raw_items:
        raise ValueError("Provide at least one budget ceiling.")
    resolved: list[float] = []
    div_rate: float | None = None
    for item in raw_items:
        parsed = common.parse_unified_budget(item)
        if parsed is None:
            raise ValueError("Budget ceiling cannot be empty.")
        amt, unit = parsed
        if unit == "div":
            if div_rate is None:
                div_rate = common.get_economy_service().get_reference_rates(league).divine_exalted
                if div_rate is None or div_rate <= 0:
                    raise ValueError(
                        f"Live Divine->Exalted rate unavailable in {league!r}; "
                        "pass Exalted budgets directly."
                    )
            amt = round(amt * div_rate, 4)
        resolved.append(amt)
    return resolved


def execute_plan_upgrades(
    *,
    budgets: Sequence[float | str] | float | str | None = None,
    floors: dict[str, float] | None = None,
    offers: list[BudgetOffer] | None = None,
    equip_slots: list[str] | None = None,
    slot: str = "main",
    objective: BudgetObjective = "dps",
    include_unfinished: bool = False,
    league: str = DEFAULT_LEAGUE,
    per_item: float | str | dict[str, Any] | None = None,
) -> dict[str, Any]:
    from poe2brain.pob.budget import plan_budget_upgrades
    from poe2brain.trade.budget_offers import CN_PLAN_HINT, discover_budget_offers

    if per_item is not None:
        return _execute_per_item_plan(
            per_item=per_item,
            floors=floors,
            offers=offers,
            equip_slots=equip_slots,
            include_unfinished=include_unfinished,
            slot=slot,
            objective=objective,
            league=league,
        )
    if budgets is None and (not offers or any(o.price_exalted is not None for o in offers)):
        raise ValueError("A budget is required for priced items and live searches")
    ex_budgets = (
        _resolve_plan_budgets_exalted(budgets, league=league) if budgets is not None else []
    )
    if offers is None:
        require_international("Live budget upgrade listings", CN_PLAN_HINT)
    elif include_unfinished:
        raise ValueError("Unfinished comparisons require live equipment slots.")
    elif equip_slots:
        raise ValueError("Choose one candidate source: offers or equip_slots.")
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot)
    if offers is None:
        offers, source = discover_budget_offers(
            svc,
            common.get_trade2_client(),
            slot=slot,
            equip_slots=equip_slots,
            include_unfinished=include_unfinished,
            budgets=ex_budgets,
            objective=objective,
            league=league,
        )
    else:
        offers = [
            offer.model_copy(
                update={"item_text": common.normalize_item_text_for_pob2(offer.item_text)}
            )
            for offer in offers
        ]
        source = {"kind": "supplied"}
    report = plan_budget_upgrades(
        svc, slot=slot, offers=offers, budgets=ex_budgets, objective=objective, floors=floors
    )
    return {**report.model_dump(mode="json"), "offer_source": source}


def _execute_per_item_plan(
    *,
    per_item: float | str | dict[str, Any],
    floors: dict[str, float] | None,
    offers: list[BudgetOffer] | None,
    equip_slots: list[str] | None,
    include_unfinished: bool,
    slot: str,
    objective: BudgetObjective,
    league: str,
) -> dict[str, Any]:
    """Cap every purchase separately and re-measure PoB2 weights after each tentative buy."""
    from poe2brain.trade.budget_offers import CN_PLAN_HINT
    from poe2brain.trade.gear_planner import plan_per_item_upgrades

    if offers is not None or include_unfinished:
        raise ValueError("per_item plans search live listings for the chosen equip_slots only.")
    require_international("Live per-item upgrade listings", CN_PLAN_HINT)
    cap: float | dict[str, float | None] | None
    if isinstance(per_item, dict):
        # {"Helmet": 1, "Gloves": null}: a blank/None/"any" cap means no price limit.
        cap = {
            str(k): (
                None
                if v is None or str(v).strip().lower() in ("", "any", "none")
                else _resolve_plan_budgets_exalted([v], league=league)[0]
            )
            for k, v in per_item.items()
        }
    elif str(per_item).strip().lower() in ("", "any", "none"):
        cap = None
    else:
        (cap,) = _resolve_plan_budgets_exalted([per_item], league=league)
    slots = list(dict.fromkeys([*(equip_slots or []), *(cap if isinstance(cap, dict) else [])]))
    if not slots:
        raise ValueError("per_item plans need equip_slots, e.g. Helmet, Gloves, Body Armour.")
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot)
    return plan_per_item_upgrades(
        svc,
        common.get_trade2_client(),
        slot=slot,
        equip_slots=slots,
        per_item_max=cap,
        objective=objective,
        league=league,
        floors=floors,
    )


def execute_price_history(
    query: str, *, league: str, days: int, category: str | None = None
) -> dict[str, Any]:
    require_text_for_socket_query(query)
    return common.get_economy_service().get_price_history(
        query, league=league, days=days, category=category
    )


@common._mcp_tool
def poe2_currency_price(
    query: str,
    league: str = DEFAULT_LEAGUE,
    category: str | None = None,
    history: bool = False,
    days: int = 7,
) -> dict[str, Any]:
    """Prices in Ex. category=base samples normal ilvl 80+."""

    def _run() -> dict[str, Any]:
        if history:
            return execute_price_history(query, league=league, days=days, category=category)
        require_text_for_socket_query(query)
        econ = common.get_economy_service()
        rates = econ.get_reference_rates(league)
        freshness = (
            econ.get_snapshot_freshness(league)
            if hasattr(econ, "get_snapshot_freshness")
            else {}
        )
        if query.strip().lower() in ("rates", "reference", "all"):
            out_rates = rates.model_dump(mode="json")
            if freshness:
                out_rates["fetched_at"] = freshness["fetched_at"]
                out_rates["data_age_seconds"] = freshness["data_age_seconds"]
            return out_rates
        quote = econ.get_price(query, league=league, category=category)
        if quote is None:
            raise KeyError(f"No market quote found for {query!r} in {league!r}.")
        out = quote.model_dump(mode="json")
        out["reference_rates"] = {
            "exalted": 1.0,
            "chaos_exalted": rates.chaos_exalted,
            "divine_exalted": rates.divine_exalted,
        }
        if freshness:
            out["fetched_at"] = freshness["fetched_at"]
            out["data_age_seconds"] = freshness["data_age_seconds"]
        return out

    return common._safe_tool_call(_run)


def execute_market_replay(
    *,
    since: str | None = None,
    date: str | None = None,
    item: str | None = None,
    league: str = DEFAULT_LEAGUE,
    category: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    from poe2brain.trade.market_replay import load_market_archive, replay_market

    econ = common.get_economy_service()
    if not econ.remote_snapshot_manifest_url:
        raise ValueError("Remote market sync is disabled.")
    archive = load_market_archive(econ.http_client, econ.remote_snapshot_manifest_url)
    return replay_market(
        archive,
        league=normalize_league_name(league),
        since=since,
        date=date,
        item=item,
        category=category,
        limit=limit,
    )


@common._mcp_tool
def poe2_market_scan(
    category: str | None = None,
    min_volume_divine: float = 5.0,
    league: str = DEFAULT_LEAGUE,
    limit: int = 20,
    since: str | None = None,
    date: str | None = None,
    item: str | None = None,
) -> dict[str, Any]:
    """Movers, spreads and daily price replay."""

    def _run() -> dict[str, Any]:
        if since is not None or date is not None or item is not None:
            return execute_market_replay(
                since=since,
                date=date,
                item=item,
                league=league,
                category=category,
                limit=limit,
            )
        econ = common.get_economy_service()
        rates = econ.get_reference_rates(league)
        freshness = (
            econ.get_snapshot_freshness(league)
            if hasattr(econ, "get_snapshot_freshness")
            else {}
        )
        opps = econ.scan_market_opportunities(
            league=league,
            category=category,
            min_volume_divine=min_volume_divine,
            limit=limit,
        )
        out_scan: dict[str, Any] = {
            "league": league,
            "category": category,
            "min_volume_divine": min_volume_divine,
            "divine_exalted": rates.divine_exalted,
            "chaos_exalted": rates.chaos_exalted,
            "count": len(opps),
            "opportunities": [o.model_dump(mode="json") for o in opps],
        }
        if freshness:
            out_scan["fetched_at"] = freshness["fetched_at"]
            out_scan["data_age_seconds"] = freshness["data_age_seconds"]
        return out_scan

    return common._safe_tool_call(_run)


@common._mcp_tool
def poe2_boss_ev(
    league: str = DEFAULT_LEAGUE,
    encounter: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Entry costs vs chase drops."""

    def _run() -> dict[str, Any]:
        econ = common.get_economy_service()
        return econ.compare_boss_ev(
            league=league,
            encounter=encounter,
            force_refresh=force_refresh,
        )

    return common._safe_tool_call(_run)


def execute_farming_strategy(
    *,
    stage: str = "early",
    budget: str | float | int | None = None,
    focus: str = "balanced",
    slot: str | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    map_tier: int | None = None,
    atlas_points: int | None = None,
) -> dict[str, Any]:
    if map_tier is not None:
        from poe2brain.pob.encounters import map_check

        slot = slot or "main"
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        return map_check(svc, common.get_knowledge_service().db, slot, map_tier)

    from poe2brain.trade.farming import recommend_farming_strategies

    norm_stage = stage.strip().lower()
    if norm_stage not in ("day1", "early", "mid", "endgame"):
        raise ValueError(f"Unsupported stage {stage!r}; expected day1|early|mid|endgame.")
    norm_focus = focus.strip().lower()
    if norm_focus not in ("balanced", "steady", "jackpot", "speed"):
        raise ValueError(f"Unsupported focus {focus!r}; expected balanced|steady|jackpot|speed.")

    econ = common.get_economy_service()
    budget_ex: float | None = None
    if budget is not None:
        parsed = common.parse_unified_budget(budget)
        if parsed is not None:
            amt, unit = parsed
            if unit == "div":
                rates = econ.get_reference_rates(league, force_refresh=force_refresh)
                if rates.divine_exalted is None or rates.divine_exalted <= 0:
                    raise ValueError(f"Divine Orb rate is unavailable for {league!r}.")
                budget_ex = amt * float(rates.divine_exalted)
            else:
                budget_ex = amt

    b_stats = None
    if slot:
        b_svc = common.get_build_service()
        common.ensure_pob_slot_loaded(b_svc, slot=slot, require_existing=True)
        b_stats = b_svc.audit_build(slot=slot).sustainable_pinnacle_stats

    return recommend_farming_strategies(
        econ,
        league=league,
        stage=norm_stage,  # type: ignore[arg-type]
        budget_exalted=budget_ex,
        focus=norm_focus,  # type: ignore[arg-type]
        build_stats=b_stats,
        slot_name=slot,
        force_refresh=force_refresh,
        atlas_points=atlas_points,
    )


@common._mcp_tool
def poe2_farming_strategy(
    stage: Literal["day1", "early", "mid", "endgame"] = "early",
    budget: str | float | int | None = None,
    focus: Literal["balanced", "steady", "jackpot", "speed"] = "balanced",
    slot: str | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    map_tier: int | None = None,
    atlas_points: int | None = None,
) -> dict[str, Any]:
    """Rank farms or check a map by tier and rarity."""
    return common._safe_tool_call(
        lambda: execute_farming_strategy(
            stage=stage,
            budget=budget,
            focus=focus,
            slot=slot,
            league=league,
            force_refresh=force_refresh,
            map_tier=map_tier,
            atlas_points=atlas_points,
        )
    )


def execute_scan_arbitrage(
    *,
    budget: str | float | None = None,
    gold: int | None = None,
    min_volume_divine: float = 2.0,
    min_roi_pct: float = 5.0,
    max_investment_divine: float | None = None,
    max_gold_per_cycle: int | None = None,
    starting_exalted: float | None = None,
    gold_budget: int | None = None,
    target_divine: float | None = None,
    live_books: bool = True,
    include_encounter_gated: bool = True,
    limit: int = 25,
    force_refresh: bool = False,
    league: str = DEFAULT_LEAGUE,
    chain: list[str] | None = None,
) -> dict[str, Any]:
    scanner = common.get_arbitrage_scanner()
    parsed_budget = common.parse_unified_budget(budget)
    is_ladder = starting_exalted is not None or gold_budget is not None or target_divine is not None

    if chain is not None:
        from poe2brain.trade.arbitrage_orderbook import evaluate_chain

        if is_ladder:
            raise ValueError("Use chain separately from ladder parameters. Size it with budget.")
        return evaluate_chain(
            scanner.economy,
            scanner.trade2,
            chain,
            league=league,
            budget=parsed_budget,
            gold=gold,
            live_books=live_books,
            force_refresh=force_refresh,
        )

    if is_ladder:
        eff_start_ex = starting_exalted
        if eff_start_ex is None and parsed_budget is not None:
            amt, unit = parsed_budget
            if unit == "div":
                div_ex = scanner.economy.get_reference_rates(league).divine_exalted
                if div_ex is None or div_ex <= 0:
                    raise ValueError(f"Divine Orb rate is unavailable for {league!r}.")
                eff_start_ex = amt * div_ex
            else:
                eff_start_ex = amt
        if eff_start_ex is None:
            eff_start_ex = 250.0
        eff_gold = (
            gold_budget if gold_budget is not None else (gold if gold is not None else 80_000)
        )
        eff_target_div = target_divine if target_divine is not None else 50.0
        ladder = scanner.build_compounding_ladder(
            starting_exalted=eff_start_ex,
            gold_budget=eff_gold,
            target_divine=eff_target_div,
            league=league,
            min_volume_divine=min_volume_divine,
            include_live_exchange=live_books,
            force_refresh=force_refresh,
        )
        return ladder.model_dump(mode="json")

    eff_max_inv_div = max_investment_divine
    if eff_max_inv_div is None and parsed_budget is not None:
        amt, unit = parsed_budget
        if unit == "div":
            eff_max_inv_div = amt
        else:
            div_ex = scanner.economy.get_reference_rates(league).divine_exalted
            if div_ex is None or div_ex <= 0:
                raise ValueError(f"Divine Orb rate is unavailable for {league!r}.")
            eff_max_inv_div = round(amt / div_ex, 4)

    eff_max_gold = max_gold_per_cycle if max_gold_per_cycle is not None else gold

    report = scanner.scan_all(
        league=league,
        min_volume_divine=min_volume_divine,
        min_roi_pct=min_roi_pct,
        max_investment_divine=eff_max_inv_div,
        max_gold_per_cycle=eff_max_gold,
        include_live_exchange=live_books,
        include_encounter_gated=include_encounter_gated,
        limit=limit,
        force_refresh=force_refresh,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_scan_arbitrage(
    budget: str | float | None = None,
    gold: int | None = None,
    min_volume_divine: float = 2.0,
    min_roi_pct: float = 5.0,
    max_investment_divine: float | None = None,
    max_gold_per_cycle: int | None = None,
    starting_exalted: float | None = None,
    gold_budget: int | None = None,
    target_divine: float | None = None,
    live_books: bool = True,
    include_encounter_gated: bool = True,
    limit: int = 25,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    open_browser: bool = False,
    chain: list[str] | None = None,
) -> dict[str, Any]:
    """Arbitrage, currency chains or Gold ladders."""
    return common._safe_tool_call(
        lambda: execute_scan_arbitrage(
            chain=chain,
            budget=budget,
            gold=gold,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold_per_cycle,
            starting_exalted=starting_exalted,
            gold_budget=gold_budget,
            target_divine=target_divine,
            live_books=live_books,
            include_encounter_gated=include_encounter_gated,
            limit=limit,
            league=league,
            force_refresh=force_refresh,
        ),
        open_browser=open_browser or None,
    )


@common._mcp_tool
def poe2_parse_item(item_text: str) -> dict[str, Any]:
    """Clipboard to PoB item text."""

    def _run() -> dict[str, Any]:
        from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

        parsed = parse_clipboard_item(item_text)
        out = parsed.model_dump(mode="json")
        out["pob_item_text"] = parsed_item_to_pob2_text(parsed)
        return out

    return common._safe_tool_call(_run)


def execute_price_check(
    item_text: str, *, league: str, roll_tolerance: float, securable_only: bool, slot: str | None
) -> dict[str, Any]:
    require_text_for_socket_query(item_text)
    res = common.get_trade_advisor().price_check_item(
        item_text,
        league=league,
        roll_tolerance=roll_tolerance,
        securable_only=securable_only,
    )
    out = res.model_dump(mode="json")
    if slot:
        from poe2brain.trade.item_parser import parse_clipboard_item
        from poe2brain.trade.link_builder import build_trade_link

        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        swap = svc.diff_item(
            item_text, slot=slot, price_exalted=res.recommended_market_value_exalted
        )
        out["swap"] = swap.model_dump(mode="json")
        item = parse_clipboard_item(item_text)
        fit = swap.item_fit or {}
        if item.rarity in {"normal", "magic", "rare"}:
            base = build_trade_link(
                base_type=item.base_type,
                min_ilvl=item.item_level,
                min_sockets=item.rune_sockets or None,
                min_quality=item.quality or None,
                rarity="normal",
                corrupted=False,
                league=league,
                fetch_sample=10,
                trade2_client=common.get_trade2_client(),
            )
            out["clean_base"] = base.model_dump(mode="json", exclude={"sample_listings"})
        if fit.get("verdict") == "upgrade":
            out["verdict"] = "equip"
        elif not swap.is_brick and res.craft_verdict == "slam_or_craft":
            out["verdict"] = "craft"
        else:
            out["verdict"] = "sell" if res.recommended_market_value_exalted else "unpriced"
    return out


@common._mcp_tool
def poe2_price_check(
    item_text: str,
    securable_only: bool = True,
    league: str = DEFAULT_LEAGUE,
    roll_tolerance: float = 0.9,
    open_browser: bool = False,
    slot: str | None = None,
) -> dict[str, Any]:
    """Price a paste. Set slot for PoB2 delta and verdict."""
    return common._safe_tool_call(
        lambda: execute_price_check(
            item_text,
            league=league,
            roll_tolerance=roll_tolerance,
            securable_only=securable_only,
            slot=slot,
        ),
        open_browser=open_browser or None,
    )


@common._mcp_tool
def poe2_find_upgrades(
    equip_slot: str,
    max_exalted: float | None = 50.0,
    min_spirit: int = 0,
    securable_only: bool = True,
    slot: str = "main",
    build_source: str | None = None,
    objective: str = "FullDPS",
    league: str = DEFAULT_LEAGUE,
    limit: int = 10,
    no_pob: bool = False,
    normalize_craft_topoff: bool = True,
    include_unfinished: bool = False,
    stat_filters: list[str] | None = None,
    open_browser: bool = False,
    req: dict | None = None,
    weights: dict | None = None,
) -> dict[str, Any]:
    """Rank gains, rolls or value per Ex."""
    return common._safe_tool_call(
        lambda: execute_find_upgrades(
            equip_slot=equip_slot,
            max_exalted=max_exalted,
            min_spirit=min_spirit,
            securable_only=securable_only,
            slot=slot,
            build_source=build_source,
            objective=objective,
            stat_filters=stat_filters,
            no_pob=no_pob,
            normalize_craft_topoff=normalize_craft_topoff,
            include_unfinished=include_unfinished,
            limit=limit,
            league=league,
            unique_name=(req or {}).get("unique"),
            open_trade_page=open_browser,
            rank_weights=weights,
            **{f"max_{k}": int(v) for k, v in (req or {}).items() if k in REQ_KEYS},
        ),
        open_browser=open_browser or None,
    )


@common._mcp_tool
def poe2_plan_upgrades(
    budgets: list[float | str] | str | None = None,
    offers: list[BudgetOffer] | None = None,
    equip_slots: list[str] | None = None,
    slot: str = "main",
    objective: BudgetObjective = "dps",
    include_unfinished: bool = False,
    league: str = DEFAULT_LEAGUE,
    open_browser: bool = False,
    floors: dict[str, float] | None = None,
    per_item: dict | None = None,
) -> dict[str, Any]:
    """Rank slots by PoB2 gain. Ex/Div budgets."""
    return common._safe_tool_call(
        lambda: execute_plan_upgrades(
            budgets=budgets,
            per_item=per_item,
            floors=floors,
            offers=offers,
            equip_slots=equip_slots,
            include_unfinished=include_unfinished,
            slot=slot,
            objective=objective,
            league=league,
        ),
        open_browser=open_browser or None,
    )


def execute_triage_dump(
    *,
    items: Sequence[str] | str,
    min_exalted: float = 5.0,
    roll_tolerance: float = 0.9,
    securable_only: bool = True,
    live_trade: bool = True,
    league: str = DEFAULT_LEAGUE,
    track: bool = False,
    compare_to: str | None = None,
) -> dict[str, Any]:
    from poe2brain.trade.advisor import TradeAdvisor
    from poe2brain.trade.item_parser import split_multi_item_clipboard_dump

    league = normalize_league_name(league)
    advisor = common.get_trade_advisor() if live_trade else TradeAdvisor()
    split_list = split_multi_item_clipboard_dump(items)
    report = advisor.triage_clipboard_dump(
        split_list,
        league=league,
        min_sell_exalted=min_exalted,
        roll_tolerance=roll_tolerance,
        securable_only=securable_only,
        live_trade=live_trade,
    )
    result = report.model_dump(mode="json")
    if track or compare_to is not None:
        from poe2brain.trade.stash import analyze_stash

        fetched_at = None
        if live_trade:
            fetched_at = common.get_economy_service().get_snapshot_freshness(league)["fetched_at"]
        result["stash"] = analyze_stash(
            report,
            items,
            split_list,
            fetched_at=fetched_at,
            track=track,
            compare_to=compare_to or "previous",
        )
    return result


@common._mcp_tool
def poe2_triage_dump(
    items: list[str] | str,
    min_exalted: float = 5.0,
    securable_only: bool = True,
    live_trade: bool = True,
    roll_tolerance: float = 0.9,
    league: str = DEFAULT_LEAGUE,
    track: bool = False,
    compare_to: str | None = None,
) -> dict[str, Any]:
    """Classify items or diff saved dumps."""
    return common._safe_tool_call(
        lambda: execute_triage_dump(
            items=items,
            min_exalted=min_exalted,
            roll_tolerance=roll_tolerance,
            securable_only=securable_only,
            live_trade=live_trade,
            league=league,
            track=track,
            compare_to=compare_to,
        )
    )


def execute_trade_link(
    *,
    preset: str | None = None,
    buyout_only: bool | None = None,
    securable: bool | None = None,
    online: bool | None = None,
    from_build: str | None = None,
    league: str = DEFAULT_LEAGUE,
    status: str = "securable",
    sort: str | dict[str, str] | None = None,
    live: bool = True,
    fetch_sample: int = 0,
    category: str | None = None,
    base_type: str | None = None,
    unique_name: str | None = None,
    rarity: str | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    stats: list[Any] | dict[str, Any] | str | None = None,
    any_stats: list[Any] | str | None = None,
    min_any_match: int | None = None,
    max_any_match: int | None = None,
    count_groups: list[dict[str, Any]] | None = None,
    weighted_stats: dict[str, float] | list[Any] | None = None,
    min_weight: float | None = None,
    max_weight: float | None = None,
    exclude_stats: list[Any] | str | None = None,
    min_dps: float | None = None,
    max_dps: float | None = None,
    min_pdps: float | None = None,
    max_pdps: float | None = None,
    min_edps: float | None = None,
    max_edps: float | None = None,
    min_aps: float | None = None,
    max_aps: float | None = None,
    min_crit: float | None = None,
    max_crit: float | None = None,
    max_reload_time: float | None = None,
    min_ar: int | None = None,
    max_ar: int | None = None,
    min_ev: int | None = None,
    max_ev: int | None = None,
    min_es: int | None = None,
    max_es: int | None = None,
    min_ward: int | None = None,
    min_block: int | None = None,
    max_block: int | None = None,
    min_spirit: int | None = None,
    max_spirit: int | None = None,
    min_sockets: int | None = None,
    max_rune_sockets: int | None = None,
    min_rune_sockets: int | None = None,
    max_sockets: int | None = None,
    min_empty_sockets: int | None = None,
    max_level: int | None = None,
    min_level: int | None = None,
    max_str: int | None = None,
    max_dex: int | None = None,
    max_int: int | None = None,
    min_map_tier: int | None = None,
    max_map_tier: int | None = None,
    min_revives: int | None = None,
    min_pack_size: int | None = None,
    min_map_bonus: int | None = None,
    min_map_iir: int | None = None,
    min_map_gold: int | None = None,
    min_map_exp: int | None = None,
    ultimatum_hint: str | None = None,
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    min_gem_sockets: int | None = None,
    max_gem_sockets: int | None = None,
    gem_level: int | None = None,
    gem_sockets: int | None = None,
    min_area_level: int | None = None,
    min_stack_size: int | None = None,
    min_unidentified_tier: int | None = None,
    corrupted: bool | Literal["yes", "no", "any"] | None = None,
    twice_corrupted: bool | None = None,
    identified: bool | None = None,
    fractured: bool | None = None,
    desecrated: bool | None = None,
    veiled: bool | None = None,
    sanctified: bool | None = None,
    mirrored: bool | None = None,
    crafted: bool | None = None,
    mutated: bool | None = None,
    foreseeing: bool | None = None,
    min_price: float | int | str | None = None,
    max_price: float | int | str | None = None,
    price_currency: str | None = None,
    max_gold_fee: int | None = None,
    indexed: str | None = None,
    collapse_by_account: bool = False,
    sale_type: str | None = None,
    seller_account: str | None = None,
    exchange_want: list[str] | str | None = None,
    exchange_have: list[str] | str | None = None,
    min_stock: int | None = None,
    list_presets: bool = False,
    search_stats: str | None = None,
    search_domain: str = "explicit",
    search_limit: int = 10,
) -> dict[str, Any]:
    from poe2brain.trade.link_builder import (
        build_trade_link,
        list_trade_presets,
        search_trade_stats,
    )

    if list_presets:
        presets = list_trade_presets()
        return {
            "count": len(presets),
            "presets": [p.model_dump(mode="json") for p in presets],
        }

    if search_stats is not None:
        hits = search_trade_stats(
            search_stats,
            category=category,
            domain=search_domain,
            limit=search_limit,
        )
        return {
            "query": search_stats,
            "category": category,
            "domain": search_domain,
            "count": len(hits),
            "stats": [h.model_dump(mode="json") for h in hits],
        }

    def _as_list(val: Any) -> Any:
        if isinstance(val, str):
            return [val]
        return val

    res = build_trade_link(
        preset=preset,
        buyout_only=buyout_only,
        securable=securable,
        online=online,
        from_build=from_build,
        league=league,
        status=status,
        sort=sort,
        live=live,
        fetch_sample=fetch_sample,
        category=category,
        base_type=base_type,
        unique_name=unique_name,
        rarity=rarity,
        min_ilvl=min_ilvl,
        max_ilvl=max_ilvl,
        min_quality=min_quality,
        max_quality=max_quality,
        stats=_as_list(stats),
        any_stats=_as_list(any_stats),
        min_any_match=min_any_match,
        max_any_match=max_any_match,
        count_groups=count_groups,
        weighted_stats=weighted_stats,
        min_weight=min_weight,
        max_weight=max_weight,
        exclude_stats=_as_list(exclude_stats),
        min_dps=min_dps,
        max_dps=max_dps,
        min_pdps=min_pdps,
        max_pdps=max_pdps,
        min_edps=min_edps,
        max_edps=max_edps,
        min_aps=min_aps,
        max_aps=max_aps,
        min_crit=min_crit,
        max_crit=max_crit,
        max_reload_time=max_reload_time,
        min_ar=min_ar,
        max_ar=max_ar,
        min_ev=min_ev,
        max_ev=max_ev,
        min_es=min_es,
        max_es=max_es,
        min_ward=min_ward,
        min_block=min_block,
        max_block=max_block,
        min_spirit=min_spirit,
        max_spirit=max_spirit,
        min_sockets=min_sockets,
        max_rune_sockets=max_rune_sockets,
        min_rune_sockets=min_rune_sockets,
        max_sockets=max_sockets,
        min_empty_sockets=min_empty_sockets,
        max_level=max_level,
        min_level=min_level,
        max_str=max_str,
        max_dex=max_dex,
        max_int=max_int,
        min_map_tier=min_map_tier,
        max_map_tier=max_map_tier,
        min_revives=min_revives,
        min_pack_size=min_pack_size,
        min_map_bonus=min_map_bonus,
        min_map_iir=min_map_iir,
        min_map_gold=min_map_gold,
        min_map_exp=min_map_exp,
        ultimatum_hint=ultimatum_hint,
        gem_level=gem_level,
        gem_sockets=gem_sockets,
        min_gem_level=min_gem_level,
        max_gem_level=max_gem_level,
        min_gem_sockets=min_gem_sockets,
        max_gem_sockets=max_gem_sockets,
        min_area_level=min_area_level,
        min_stack_size=min_stack_size,
        min_unidentified_tier=min_unidentified_tier,
        corrupted=corrupted,
        twice_corrupted=twice_corrupted,
        identified=identified,
        fractured=fractured,
        desecrated=desecrated,
        veiled=veiled,
        sanctified=sanctified,
        mirrored=mirrored,
        crafted=crafted,
        mutated=mutated,
        foreseeing=foreseeing,
        min_price=min_price,
        max_price=max_price,
        price_currency=price_currency,
        max_gold_fee=max_gold_fee,
        indexed=indexed,
        collapse_by_account=collapse_by_account,
        sale_type=sale_type,
        seller_account=seller_account,
        exchange_want=exchange_want,
        exchange_have=exchange_have,
        min_stock=min_stock,
        trade2_client=common.get_trade2_client() if live else None,
    )
    return res.model_dump(mode="json")


@common._mcp_tool
def poe2_trade_link(
    preset: str | None = None,
    category: str | None = None,
    base_type: str | None = None,
    unique_name: str | None = None,
    rarity: str | None = None,
    stats: list[Any] | dict[str, Any] | str | None = None,
    any_stats: list[Any] | str | None = None,
    min_any_match: int | None = None,
    max_any_match: int | None = None,
    count_groups: list[dict[str, Any]] | None = None,
    weighted_stats: dict[str, float] | list[Any] | None = None,
    min_weight: float | None = None,
    max_weight: float | None = None,
    exclude_stats: list[Any] | str | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    min_dps: float | None = None,
    max_dps: float | None = None,
    min_pdps: float | None = None,
    min_edps: float | None = None,
    min_aps: float | None = None,
    min_crit: float | None = None,
    max_reload_time: float | None = None,
    min_ar: int | None = None,
    min_ev: int | None = None,
    min_es: int | None = None,
    min_ward: int | None = None,
    min_block: int | None = None,
    min_spirit: int | None = None,
    min_sockets: int | None = None,
    max_sockets: int | None = None,
    min_empty_sockets: int | None = None,
    max_level: int | None = None,
    max_str: int | None = None,
    max_dex: int | None = None,
    max_int: int | None = None,
    min_map_tier: int | None = None,
    max_map_tier: int | None = None,
    min_revives: int | None = None,
    min_pack_size: int | None = None,
    min_map_bonus: int | None = None,
    min_map_iir: int | None = None,
    min_map_gold: int | None = None,
    min_map_exp: int | None = None,
    ultimatum_hint: str | None = None,
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    min_gem_sockets: int | None = None,
    min_area_level: int | None = None,
    min_stack_size: int | None = None,
    min_unidentified_tier: int | None = None,
    corrupted: bool | Literal["yes", "no", "any"] | None = None,
    twice_corrupted: bool | None = None,
    identified: bool | None = None,
    fractured: bool | None = None,
    desecrated: bool | None = None,
    veiled: bool | None = None,
    sanctified: bool | None = None,
    mirrored: bool | None = None,
    crafted: bool | None = None,
    mutated: bool | None = None,
    foreseeing: bool | None = None,
    min_price: float | int | str | None = None,
    max_price: float | int | str | None = None,
    price_currency: str | None = None,
    max_gold_fee: int | None = None,
    indexed: str | None = None,
    collapse_by_account: bool = False,
    sale_type: str | None = None,
    seller_account: str | None = None,
    status: str = "securable",
    sort: str | dict[str, str] | None = None,
    league: str = DEFAULT_LEAGUE,
    live: bool = True,
    fetch_sample: int = 0,
    exchange_want: list[str] | str | None = None,
    exchange_have: list[str] | str | None = None,
    min_stock: int | None = None,
    list_presets: bool = False,
    search_stats: str | None = None,
    search_domain: str = "explicit",
    search_limit: int = 10,
    open_browser: bool = False,
    buyout_only: bool | None = None,
    securable: bool | None = None,
    online: bool | None = None,
    from_build: str | None = None,
    max_pdps: float | None = None,
    max_edps: float | None = None,
    max_aps: float | None = None,
    max_crit: float | None = None,
    max_ar: int | None = None,
    max_ev: int | None = None,
    max_es: int | None = None,
    max_block: int | None = None,
    max_spirit: int | None = None,
    max_rune_sockets: int | None = None,
    min_rune_sockets: int | None = None,
    min_level: int | None = None,
    max_gem_sockets: int | None = None,
    gem_level: int | None = None,
    gem_sockets: int | None = None,
) -> dict[str, Any]:
    """Trade2 URL. stats=query:min[:max], weighted_stats=query:weight. Open prefilled_url."""
    return common._safe_tool_call(
        lambda: execute_trade_link(
            preset=preset,
            buyout_only=buyout_only,
            securable=securable,
            online=online,
            from_build=from_build,
            league=league,
            status=status,
            sort=sort,
            live=live,
            fetch_sample=fetch_sample,
            category=category,
            base_type=base_type,
            unique_name=unique_name,
            rarity=rarity,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
            min_quality=min_quality,
            max_quality=max_quality,
            stats=stats,
            any_stats=any_stats,
            min_any_match=min_any_match,
            max_any_match=max_any_match,
            count_groups=count_groups,
            weighted_stats=weighted_stats,
            min_weight=min_weight,
            max_weight=max_weight,
            exclude_stats=exclude_stats,
            min_dps=min_dps,
            max_dps=max_dps,
            min_pdps=min_pdps,
            max_pdps=max_pdps,
            min_edps=min_edps,
            max_edps=max_edps,
            min_aps=min_aps,
            max_aps=max_aps,
            min_crit=min_crit,
            max_crit=max_crit,
            max_reload_time=max_reload_time,
            min_ar=min_ar,
            max_ar=max_ar,
            min_ev=min_ev,
            max_ev=max_ev,
            min_es=min_es,
            max_es=max_es,
            min_ward=min_ward,
            min_block=min_block,
            max_block=max_block,
            min_spirit=min_spirit,
            max_spirit=max_spirit,
            min_sockets=min_sockets,
            max_rune_sockets=max_rune_sockets,
            min_rune_sockets=min_rune_sockets,
            max_sockets=max_sockets,
            min_empty_sockets=min_empty_sockets,
            max_level=max_level,
            min_level=min_level,
            max_str=max_str,
            max_dex=max_dex,
            max_int=max_int,
            min_map_tier=min_map_tier,
            max_map_tier=max_map_tier,
            min_revives=min_revives,
            min_pack_size=min_pack_size,
            min_map_bonus=min_map_bonus,
            min_map_iir=min_map_iir,
            min_map_gold=min_map_gold,
            min_map_exp=min_map_exp,
            ultimatum_hint=ultimatum_hint,
            gem_level=gem_level,
            gem_sockets=gem_sockets,
            min_gem_level=min_gem_level,
            max_gem_level=max_gem_level,
            min_gem_sockets=min_gem_sockets,
            max_gem_sockets=max_gem_sockets,
            min_area_level=min_area_level,
            min_stack_size=min_stack_size,
            min_unidentified_tier=min_unidentified_tier,
            corrupted=corrupted,
            twice_corrupted=twice_corrupted,
            identified=identified,
            fractured=fractured,
            desecrated=desecrated,
            veiled=veiled,
            sanctified=sanctified,
            mirrored=mirrored,
            crafted=crafted,
            mutated=mutated,
            foreseeing=foreseeing,
            min_price=min_price,
            max_price=max_price,
            price_currency=price_currency,
            max_gold_fee=max_gold_fee,
            indexed=indexed,
            collapse_by_account=collapse_by_account,
            sale_type=sale_type,
            seller_account=seller_account,
            exchange_want=exchange_want,
            exchange_have=exchange_have,
            min_stock=min_stock,
            list_presets=list_presets,
            search_stats=search_stats,
            search_domain=search_domain,
            search_limit=search_limit,
        ),
        open_browser=open_browser or None,
    )
