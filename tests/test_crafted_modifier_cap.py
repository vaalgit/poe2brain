# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 1.0: an item holds at most one Crafted modifier.

Essences (Lesser/normal/Greater/Perfect/Corrupted), Alloys and Essence of the Breach all add a
Crafted modifier, so the game refuses e.g. Sovereign Alloy on a belt that already carries a
Greater Essence mod ("This item already has a crafted modifier"). The cap and the set of
crafted-adding levers come from synced GGG text, never from a per-item table.
"""

from __future__ import annotations

import random
import sqlite3
import sys
from pathlib import Path

import pytest

from poe2brain.crafting import (
    CraftingMod,
    CraftingPlanner,
    CraftingState,
    ModPoolEngine,
    plan_craft_v2,
    recommend_craft_next,
)
from poe2brain.crafting.hypergraph import HypergraphSspSolver
from poe2brain.crafting.mdp_solver import CraftingMdpSolver, PriceBook
from poe2brain.crafting.mechanics import OperatorKind, crafted_modifier_limit
from poe2brain.i18n.modifiers import normalize_zh_item_clipboard
from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.gamedata.ee2_parsers import (  # noqa: E402
    align_guaranteed_display_tiers,
    drop_removed_guaranteed_grants,
)

BELT_TARGETS = ["IncreasedLife8", "AlloyEffectOfResistanceMods1"]

CRAFTED_BELT = """Item Class: Belts
Rarity: Rare
Doom Cinch
Heavy Belt
--------
Item Level: 82
--------
+128 to maximum Life (crafted)
+31% to Fire Resistance
+28% to Cold Resistance
"""


@pytest.fixture(scope="module")
def engine() -> ModPoolEngine:
    with ModPoolEngine() as eng:
        yield eng


def _mod(engine: ModPoolEngine, query: str, *, crafted: bool = False) -> CraftingMod:
    entry = engine.resolve_target("Belts", query, 82).matching_entries[0]
    return CraftingMod.from_entry(entry, crafted=crafted)


def _essence_life(engine: ModPoolEngine) -> CraftingMod:
    base = engine.resolve_base("Heavy Belt")
    lever = engine.resolve_lever("Greater Essence of the Body")
    entry = engine._catalog.lookup_forced_mod_entry(base, lever)
    assert entry is not None and entry.mod_id == "IncreasedLife8"
    return CraftingMod.from_entry(entry, crafted=True)


def _belt_state(engine: ModPoolEngine, mods: list[CraftingMod]) -> CraftingState:
    return CraftingState(
        base=engine.resolve_base("Heavy Belt"), ilvl=82, rarity=ItemRarity.RARE, mods=mods
    )


# --- the rule is parsed from GGG's synced Crafted keyword ------------------------------------


def test_crafted_limit_parsed_from_keyword_text() -> None:
    text = (
        "Some methods of item crafting guarantee that a specific Modifier will be crafted onto "
        "the item. An item can only have one Crafted Modifier, and it cannot be Fractured."
    )
    assert crafted_modifier_limit(text) == 1
    assert crafted_modifier_limit(text.replace("one Crafted Modifier", "2 Crafted Modifiers")) == 2
    # Missing or reworded keyword is an explicit gap (no cap), never a stale constant.
    assert crafted_modifier_limit(None) is None
    assert crafted_modifier_limit("An item can only have one Crafted Modifier.") is None


def test_synced_keyword_caps_crafted_mods_at_one(engine: ModPoolEngine) -> None:
    assert engine.kernel.crafted_limit == 1


@pytest.mark.parametrize(
    ("lever", "adds"),
    [
        ("Lesser Essence of the Body", True),
        ("Greater Essence of the Body", True),
        ("Perfect Essence of the Body", True),
        ("Sovereign Alloy", True),
        ("Exalted Orb", False),
        ("Orb of Augmentation", False),
    ],
)
def test_crafted_adding_levers_derived_from_descriptions(
    engine: ModPoolEngine, lever: str, adds: bool
) -> None:
    spec = engine.kernel.operator_for(engine.resolve_lever(lever))
    assert spec is not None
    assert spec.rule.adds_crafted is adds


# --- kernel: essence then alloy is refused ----------------------------------------------------


def test_alloy_refused_after_essence(engine: ModPoolEngine) -> None:
    state = _belt_state(engine, [_essence_life(engine), _mod(engine, "T1 Fire Resistance")])
    assert state.has_crafted and state.crafted_count == 1
    assert engine.kernel.crafted_cap_reached(state)

    for name in ("Sovereign Alloy", "Perfect Essence of the Body"):
        lever = engine.resolve_lever(name)
        with pytest.raises(ValueError, match="already has a crafted modifier"):
            engine.kernel.validate_preconditions(state, lever)

    legal = {a.lever_name for a in engine.enumerate_legal_actions(state, set(BELT_TARGETS))}
    assert legal, "non-crafting levers stay legal"
    assert not {n for n in legal if "Alloy" in n or "Essence" in n}


def test_alloy_still_legal_without_crafted_mod(engine: ModPoolEngine) -> None:
    life = CraftingMod.from_entry(
        engine.resolve_target("Belts", "IncreasedLife8", 82).matching_entries[0]
    )
    state = _belt_state(engine, [life, _mod(engine, "T1 Fire Resistance")])
    assert not state.has_crafted
    engine.kernel.validate_preconditions(state, engine.resolve_lever("Sovereign Alloy"))
    legal = {a.lever_name for a in engine.enumerate_legal_actions(state, set(BELT_TARGETS))}
    assert "Sovereign Alloy" in legal


def test_sinistral_crystallisation_alloy_removes_only_prefixes(engine: ModPoolEngine) -> None:
    prefixes = [_mod(engine, "IncreasedLife8"), _mod(engine, "T1 Armour")]
    suffixes = [_mod(engine, "T1 Fire Resistance"), _mod(engine, "T1 Cold Resistance")]
    assert {m.affix_side for m in prefixes} == {AffixSide.PREFIX}
    assert {m.affix_side for m in suffixes} == {AffixSide.SUFFIX}
    state = _belt_state(engine, prefixes + suffixes)
    suffix_ids = {m.mod_id for m in suffixes}
    prefix_ids = {m.mod_id for m in prefixes}

    for seed in range(40):
        out = engine.sample_transition(
            state,
            "Sovereign Alloy",
            ["Omen of Sinistral Crystallisation"],
            set(BELT_TARGETS),
            random.Random(seed),
        )
        ids = {m.mod_id for m in out.mods}
        assert suffix_ids <= ids, "Sinistral Crystallisation must not remove a suffix"
        assert len(prefix_ids - ids) == 1, "exactly one prefix is removed"
        assert out.crafted_count == 1, "the Alloy grant is the item's one crafted mod"
        assert "AlloyEffectOfResistanceMods1" in ids


# --- solvers never chain essence -> alloy -----------------------------------------------------


def _levers(steps) -> list[str]:
    names: list[str] = []
    for s in steps:
        for attr in ("recommended_action", "action_label", "lever", "lever_name", "action"):
            v = getattr(s, attr, None)
            if isinstance(v, str):
                names.append(v)
                break
    return names


def test_mdp_never_adds_a_second_crafted_mod(engine: ModPoolEngine) -> None:
    """No state that already holds a crafted mod may take an Essence/Alloy edge."""
    specs = [engine.resolve_target("Belts", q, 82) for q in BELT_TARGETS]
    sol = CraftingPlanner(engine).solve_mdp("Heavy Belt", 82, specs, PriceBook.build())
    crafted_states = 0
    for sid, st in enumerate(sol.states):
        if st is None or not st[10]:
            continue
        crafted_states += 1
        bad = [
            sol.actions[tr.action_idx].label
            for tr in sol.transitions[sid]
            if sol.solver._adds_crafted(sol.actions[tr.action_idx])
        ]
        assert not bad, (st, bad)
    assert crafted_states, "the essence/alloy branches must be explored at all"
    plan = CraftingPlanner(engine).plan_craft("Heavy Belt", 82, BELT_TARGETS, n_sims=300)
    names = _levers(plan.policy_steps)
    assert any("Alloy" in n for n in names)
    assert not (any("Essence" in n for n in names) and any("Alloy" in n for n in names))


def test_hypergraph_plan_never_chains_essence_and_alloy(engine: ModPoolEngine) -> None:
    conj = plan_craft_v2(
        engine,
        base="Heavy Belt",
        ilvl=82,
        want_mods=BELT_TARGETS,
        base_cost_ex=1.0,
        n_sims=300,
        use_fallback_prices=True,
    )
    for name, profile in conj.profiles.items():
        names = _levers(profile.policy_steps)
        assert not (
            any("Essence" in n for n in names) and any("Alloy" in n for n in names)
        ), (name, names)


def test_solvers_refuse_crafted_adds_on_crafted_state(engine: ModPoolEngine) -> None:
    belt = engine.resolve_base("Heavy Belt")
    specs = [engine.resolve_target("Belts", q, 82) for q in BELT_TARGETS]
    crafted = _belt_state(engine, [_essence_life(engine), _mod(engine, "T1 Fire Resistance")])
    clean = _belt_state(
        engine,
        [
            CraftingMod.from_entry(specs[0].matching_entries[0]),
            _mod(engine, "T1 Fire Resistance"),
        ],
    )
    common = dict(price_book=PriceBook.build(), base_cost_ex=1.0, can_restart=True,
                  use_fallback_prices=True)

    hyper = HypergraphSspSolver(
        engine, belt, 82, want_specs=specs, flex_raw_groups=(), jackpots=(),
        init_state=crafted, **common,
    )
    alloys = [a for a in hyper._actions_rare_perf if a.lever.name == "Sovereign Alloy"]
    assert alloys
    assert hyper.abstract_state(crafted)[10] == 1
    assert all(hyper._expand_action(hyper.abstract_state(crafted), a) is None for a in alloys)
    assert any(hyper._expand_action(hyper.abstract_state(clean), a) is not None for a in alloys)

    mdp = CraftingMdpSolver(engine, belt, 82, specs, init_state=crafted, **common)
    alloys = [
        a for a in mdp.actions
        if a.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY and a.lever.name == "Sovereign Alloy"
    ]
    assert alloys
    assert mdp.abstract_state(crafted)[10] != 0
    assert all(mdp._expand_action(mdp.abstract_state(crafted), a) is None for a in alloys)
    assert any(mdp._expand_action(mdp.abstract_state(clean), a) is not None for a in alloys)


# --- import: "(crafted)" / 已工藝 tags ----------------------------------------------------------


@pytest.mark.parametrize("use_v2", [False, True])
def test_imported_crafted_tag_blocks_alloy(engine: ModPoolEngine, use_v2: bool) -> None:
    report = recommend_craft_next(
        engine,
        CraftingPlanner(engine),
        item_text=CRAFTED_BELT,
        target_mods=BELT_TARGETS,
        use_v2=use_v2,
        offline_prices=True,
    )
    assert report.has_crafted
    labels = [o.action_label for o in report.options]
    assert not any("Alloy" in lb or "Essence" in lb for lb in labels), labels
    assert any("crafted modifier" in w for w in report.warnings)


def test_untagged_item_still_gets_alloy(engine: ModPoolEngine) -> None:
    report = recommend_craft_next(
        engine,
        CraftingPlanner(engine),
        item_text=CRAFTED_BELT.replace(" (crafted)", ""),
        target_mods=BELT_TARGETS,
        use_v2=True,
        offline_prices=True,
    )
    assert not report.has_crafted
    assert report.recommended_option is not None
    assert "Alloy" in report.recommended_option.action_label


@pytest.mark.parametrize("tag", ["(已工藝)", "（已工藝）", "(已工艺)", "（工藝）"])
def test_zh_crafted_tag_normalized(tag: str) -> None:
    header = "稀有度: 稀有\n苦痛之扣\n皮革腰帶\n--------\n"
    out = normalize_zh_item_clipboard(f"{header}+128 最大生命 {tag}")
    assert out.endswith("+128 to maximum Life (crafted)")
    assert tag not in out


# --- data fixes ---------------------------------------------------------------------------------


def _db() -> sqlite3.Connection:
    # The tracked bundled DB that scripts/sync_gamedata.py writes.
    return sqlite3.connect(REPO_ROOT / "data" / "poe2.sqlite")


def test_greater_transmute_and_augment_floor_is_44() -> None:
    with _db() as con:
        rows = dict(
            con.execute(
                "SELECT name, min_mod_level_floor FROM crafting_levers WHERE name IN "
                "('Greater Orb of Transmutation', 'Greater Orb of Augmentation')"
            ).fetchall()
        )
    assert rows == {"Greater Orb of Transmutation": 44, "Greater Orb of Augmentation": 44}


def test_swift_alloy_no_longer_grants_belt_flask_charges() -> None:
    with _db() as con:
        n = con.execute(
            "SELECT COUNT(*) FROM mod_tiers WHERE currency_name = 'Swift Alloy' "
            "AND base_group_slug = 'Belts'"
        ).fetchone()[0]
    assert n == 0


def test_essence_display_tier_matches_normal_pool() -> None:
    with _db() as con:
        bad = con.execute(
            "SELECT e.base_group_slug, e.mod_id, e.display_tier, n.display_tier "
            "FROM mod_tiers e JOIN mod_tiers n ON n.base_group_slug = e.base_group_slug "
            "AND n.mod_id = e.mod_id AND n.source_pool = 'normal' "
            "WHERE e.source_pool IN ('essence', 'perfect_essence', 'liquid') "
            "AND e.display_tier != n.display_tier LIMIT 5"
        ).fetchall()
        belt_life = con.execute(
            "SELECT display_tier FROM mod_tiers WHERE base_group_slug = 'Belts' "
            "AND source_pool = 'essence' AND mod_id = 'IncreasedLife8'"
        ).fetchone()
    assert bad == []
    assert belt_life == (3,)


def _row(row_id: str, slug: str, pool: str, mod_id: str, tier: int, currency: str = "",
         stat: str = "") -> tuple:
    row = [None] * 23
    row[0], row[1], row[2], row[3], row[10], row[15], row[22] = (
        row_id, slug, pool, mod_id, tier, currency, stat
    )
    return tuple(row)


def test_align_guaranteed_display_tiers_uses_normal_twin() -> None:
    rows = [
        _row("a", "Belts", "normal", "IncreasedLife8", 3),
        _row("b", "Belts", "essence", "IncreasedLife8", 1),
        _row("c", "Belts", "essence", "EssenceOnly1", 1),
    ]
    align_guaranteed_display_tiers(rows, 0)
    assert [r[10] for r in rows] == [3, 3, 1]


def test_drop_removed_guaranteed_grants_reads_patch_note() -> None:
    stat = "Flasks gain 0.75-1 charges per second"
    rows = [
        _row("keep", "Belts", "normal", "FlaskCharges1", 1, "", stat),
        _row("drop", "Belts", "essence", "AlloyFlask1", 1, "Swift Alloy", stat),
        _row("other", "Gloves", "essence", "AlloyFlask1", 1, "Swift Alloy", stat),
    ]
    deltas = [{
        "name": "Swift Alloy",
        "summary": "",
        "details": [
            "The Swift Alloy no longer grants Flasks Gain (0.75-1) Charges per Second "
            "when used on a Belt."
        ],
    }]
    kept, dropped = drop_removed_guaranteed_grants(rows, deltas)
    assert dropped == ["drop"]
    assert [r[0] for r in kept] == ["keep", "other"]
