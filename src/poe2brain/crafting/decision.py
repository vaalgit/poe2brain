# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Conditional single-action comparisons against a no-omen baseline."""

from __future__ import annotations

from typing import Any

from poe2brain.config import POE2_PATCH
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.mechanics import OperatorKind, fracture_excludes_desecrated
from poe2brain.crafting.odds import compute_confidence_tries
from poe2brain.crafting.planner import CraftingPlanner
from poe2brain.crafting.pool import CraftingState, LeverEntry


def compare_omen_costs(
    planner: CraftingPlanner,
    state: CraftingState,
    lever: LeverEntry,
    target: str,
    prices: dict[str, float] | None,
    *,
    synthetic: bool,
    side_split: bool,
    protect_existing: bool,
) -> dict[str, Any]:
    engine = planner.engine
    spec = engine.kernel.operator_for(lever)
    if (
        not spec
        or spec.rule.unmodeled_outcomes
        or spec.kind
        not in {
            OperatorKind.EXALT,
            OperatorKind.REGAL,
            OperatorKind.AUGMENT,
            OperatorKind.TRANSMUTE,
            OperatorKind.CHAOS,
            OperatorKind.FRACTURE,
            OperatorKind.REGULAR_ESSENCE,
            OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
        }
    ):
        raise ValueError(f"No single-step comparison model for {lever.name}")
    engine.kernel.validate_preconditions(state, lever)
    if state.rarity not in spec.allowed_rarities:
        raise ValueError(f"Requires {' or '.join(r.value for r in spec.allowed_rarities)} item")
    slug = state.base.poe2db_slug
    goal = engine.resolve_target(slug, target, ilvl=max(100, state.ilvl))
    ids = set(goal.matching_mod_ids)
    protected = set()
    if protect_existing and not synthetic:
        protected = {m.mod_id for m in planner._identify_implicit_protected_mods(state, [goal])}
    book = PriceBook.build(prices, use_fallback_prices=False)
    choices = [
        None,
        *(r.name for r in spec.omen_rules if engine.kernel._omen_fits(spec, r, state, False)),
    ]
    rows = []
    baseline_ev = None
    for name in choices:
        result = engine.evaluate_action(
            state,
            ids,
            lever.name,
            [name] if name else None,
            protected_mod_ids=protected,
            side_split=side_split,
        )
        p = result.hit_probability
        cost = book.action_cost(lever, result.omens)
        ev = cost / p if p and cost is not None else None
        if name is None:
            baseline_ev = ev
        ceiling = None
        if name and p and baseline_ev is not None:
            ceiling = baseline_ev * p - book.price_of(lever)
        rows.append(
            dict(
                omen=name,
                probability=p,
                step_ex=cost,
                expected_currency_ex=ev,
                break_even_omen_ex=ceiling,
                protected_loss=result.collateral_remove_probability,
                tries_90=compute_confidence_tries(p)["tries_90"],
                note=result.notes,
            )
        )
    priced = [r for r in rows if r["expected_currency_ex"] is not None and r["protected_loss"] == 0]
    best = min(priced, key=lambda r: r["expected_currency_ex"], default=None)
    coverage: dict[str, Any] = {"operator": spec.kind.value, "rarity": state.rarity.value}
    if spec.kind == OperatorKind.FRACTURE:
        coverage.update(
            min_mods=spec.rule.min_mods,
            excludes_desecrated=fracture_excludes_desecrated(spec.rule),
            one_attempt_per_item=True,
        )
    elif spec.rule.guaranteed:
        coverage.update(removes=spec.rule.removes, guaranteed=True)
    else:
        levels = [
            m.required_level
            for m in goal.matching_entries
            if m.source_pool == "normal" and m.weight > 0 and m.required_level >= spec.min_mod_level
        ]
        coverage.update(mod_floor=spec.min_mod_level, target_unlock_ilvl=min(levels, default=None))
        if levels and synthetic and spec.kind == OperatorKind.EXALT:
            # Include both affix sides: an unrestricted Exalt's denominator can
            # change when a tier on the opposite side unlocks.
            start = max(min(levels), state.base.drop_level, 1)
            if start <= state.ilvl:
                breaks = {
                    start,
                    *(
                        m.required_level
                        for m in engine.get_mod_tiers(slug, "normal")
                        if m.weight and start < m.required_level <= state.ilvl
                    ),
                }
                check = state.clone()
                for row in rows:

                    def probability(level: int, omen: str | None = row["omen"]) -> float:
                        check.ilvl = level
                        return engine.evaluate_action(
                            check,
                            ids,
                            lever.name,
                            [omen] if omen else None,
                            side_split=side_split,
                        ).hit_probability

                    p, level = max((probability(i), -i) for i in breaks)
                    row["best_ilvl"] = -level if p else None
                    row["best_probability"] = p
    return dict(
        base_type=state.base.name,
        ilvl=state.ilvl,
        target=goal.label,
        lever=lever.name,
        patch=POE2_PATCH,
        source="SQLite crafting_levers + mod_tiers",
        rules=coverage,
        confidence="synthetic starting item" if synthetic else "conditional on parsed item",
        cost_scope="Independent identical starts, currency only. Excludes base and reset costs.",
        side_split=side_split,
        choices=rows,
        lowest_priced_safe_action=(best["omen"] or "no_omen") if best else None,
    )
