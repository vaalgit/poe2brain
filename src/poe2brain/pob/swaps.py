# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Measure support replacements on the same skill under both enemy presets."""

from __future__ import annotations

from itertools import combinations
from typing import TYPE_CHECKING, Any

from poe2brain.pob.audit_patch_rules import _POB2_1_0_REMOVED_SUPPORTS
from poe2brain.pob.optimization import _links

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

type Row = dict[str, Any]


def _metrics(stats: Row) -> Row:
    values = {
        key: stats.get(key)
        for key in (
            "CombinedDPS",
            "Speed",
            "ManaCost",
            "ManaPerSecondCost",
            "ManaRegenRecovery",
            "SpiritReserved",
            "SpiritUnreserved",
            "ReqStr",
            "ReqDex",
            "ReqInt",
        )
    }
    cost, regen = values["ManaPerSecondCost"], values["ManaRegenRecovery"]
    gap = None if cost is None or regen is None else max(0, cost - regen)
    recovery = stats.get("ManaPerFlask")
    values["ManaDeficitPerSecond"] = gap
    values["FlaskUsesPerMinute"] = 60 * gap / recovery if recovery and gap is not None else None
    used, generated = stats.get("ChargesPerUse"), stats.get("PassiveChargesPerSecond")
    values["FlaskChargeBalancePerSecond"] = (
        generated - used * gap / recovery
        if recovery and None not in (used, generated, gap)
        else None
    )
    return values


def _shortfalls(stats: Row) -> Row:
    gaps = {}
    for name, have, need in [
        *((a, stats.get(a), stats.get("Req" + a)) for a in ("Str", "Dex", "Int")),
        ("Spirit", stats.get("SpiritUnreserved"), 0),
        ("Mana", stats.get("ManaUnreserved"), stats.get("ManaCost")),
    ]:
        if have is None or need is None:
            gaps[name] = None
        elif have < need:
            gaps[name] = need - have
    return gaps


def compare_support_swaps(
    service: BuildService,
    slot: str,
    swaps: list[str],
    *,
    max_tier: int | None = None,
    include_lineage: bool = True,
) -> Row:
    """Try each single replacement and their combination, preserving the original slot."""
    if not 1 <= len(swaps) <= 2:
        raise ValueError("Use one or two Old=New support pairs")
    active = service.list_slots()["activeSlot"]
    with service._scratch_slot(slot, prefix="swap", restore_slot=active) as scratch:
        skills = service.bridge.call("get_build_summary", {"slot": scratch})["skills"]
        index = skills["mainSocketGroup"]
        if not index:
            raise ValueError("Select a main skill first")
        group = skills["socketGroups"][index - 1]
        current = [g for g in group["gems"] if g["isSupport"] and g["enabled"]]
        catalog = service.bridge.call(
            "list_valid_supports",
            dict(
                slot=scratch,
                groupIndex=index,
                includeLineage=True,
                excludeLineageConflicts=True,
                forOptimization=True,
                excludeGems=sorted(_POB2_1_0_REMOVED_SUPPORTS),
            ),
        )
        valid = {g["gemId"]: g for g in catalog["supports"]}
        original = [g["gemId"] for g in current]
        if any(i not in valid for i in original):
            raise ValueError("Resolve inactive or incompatible existing supports first")

        def resolve(name: str, gems: list[Row]) -> Row:
            matches = [g for g in gems if name in (g["name"], g["gemId"])]
            if len(matches) != 1:
                raise ValueError(f"Expected one compatible support named {name!r}")
            return matches[0]

        changes = {}
        for pair in swaps:
            old, sep, new = pair.partition("=")
            if not sep:
                raise ValueError("Expected Old=New support names or IDs")
            key = resolve(old.strip(), current)["gemId"]
            gem = resolve(new.strip(), list(valid.values()))
            if key in changes or key == gem["gemId"]:
                raise ValueError("Choose distinct supports to replace and avoid no-op swaps")
            if (not include_lineage and gem["isLineage"]) or (
                max_tier is not None and gem["supportTier"] > max_tier
            ):
                raise ValueError(f"{new} is excluded by the lineage or tier filter")
            changes[key] = gem["gemId"]

        plans = []
        for size in range(1, len(changes) + 1):
            for keys in combinations(sorted(changes), size):
                ids = [changes[i] if i in keys else i for i in original]
                names = [valid[i]["name"] for i in ids]
                legal = len(set(ids)) == len(ids) and next(
                    _links([valid[i] for i in ids], len(ids)), None
                )
                plans.append((names, ids if legal else None))

        report = dict(
            slot=slot,
            skill=catalog["activeSkillName"],
            current=[g["name"] for g in current],
            flask_model="Regen deficit, passive charges only. Excludes leech, kills and overflow.",
        )
        for label, enemy in (("clear", "None"), ("pinnacle", "Pinnacle")):

            def trial(ids: list[str] | None, preset: str = enemy) -> Row:
                change = dict(group=index, enemyIsBoss=preset)
                if ids is not None:
                    change["supports"] = ids
                return service.bridge.call(
                    "optimization_trial", {"slot": scratch, "change": change}
                )

            baseline = trial(None)
            if "stats" not in baseline:
                raise ValueError(f"Cannot measure the selected main skill: {baseline['rejected']}")
            base = baseline["stats"]
            before = _metrics(base)
            rows = []
            for names, ids in plans:
                result = trial(ids) if ids else {"rejected": "support_family_conflict"}
                if "rejected" in result:
                    rows.append(dict(links=names, rejected=result["rejected"]))
                    continue
                after = _metrics(result["stats"])
                delta = {
                    k: v - before[k] if v is not None and before[k] is not None else None
                    for k, v in after.items()
                }
                rows.append(dict(links=names, delta=delta, shortfalls=_shortfalls(result["stats"])))
            eligible = [
                r
                for r in rows
                if "delta" in r
                and not r["shortfalls"]
                and r["delta"]["CombinedDPS"] is not None
                and r["delta"]["CombinedDPS"] > 0
            ]
            best = max(eligible, key=lambda r: r["delta"]["CombinedDPS"], default=None)
            report[label] = dict(
                before=before,
                shortfalls=_shortfalls(base),
                mana_per_flask=base.get("ManaPerFlask"),
                trials=rows,
                best_dps_links=best["links"] if best else None,
            )
        return report
