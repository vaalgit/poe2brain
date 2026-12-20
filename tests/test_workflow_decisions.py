# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import REPO_ROOT, get_pob2_paths
from poe2brain.mcp import common, crafting_tools, pob_tools
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.swaps import _metrics, compare_support_swaps
from poe2brain.pob.upgrades import GOLD_RESPEC_PRICES


def test_swaps_match_direct_calc_and_preserve_source(monkeypatch, tmp_path) -> None:
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as service:
        service.create_character("Sorceress", level=80)
        service.set_gem_links(["Spark 18/0", "Pierce I", "Multishot I"])
        service.set_config(custom_mods="+200 to all Attributes")
        service.equip_item("Rarity: NORMAL\nUltimate Mana Flask", target_slot="Flask 2")
        service.load_build(service.export_build(fmt="xml"))
        monkeypatch.setattr(common, "get_build_service", lambda: service)
        monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
        common.save_pob_slot_snapshot(service)
        before = service.export_build(fmt="xml")
        slots = service.list_slots()
        swaps = ["Pierce I=Rapid Casting II", "Multishot I=Controlled Destruction"]
        result = pob_tools.poe2_pob_supports(swaps=swaps)
        assert "clear" in result, result
        for label in ("clear", "pinnacle"):
            row = result[label]
            assert len(row["trials"]) == 3
            assert row["best_dps_links"] == ["Rapid Casting II", "Controlled Destruction"]
            delta = row["trials"][-1]["delta"]
            assert delta["ReqDex"] == -10
            assert delta["SpiritReserved"] == delta["SpiritUnreserved"] == 0
            assert delta["Speed"] > 0
            assert delta["FlaskChargeBalancePerSecond"] < 0
            assert delta["FlaskUsesPerMinute"] == pytest.approx(
                60 * delta["ManaDeficitPerSecond"] / row["mana_per_flask"]
            )
        assert (
            result["clear"]["before"]["CombinedDPS"] > result["pinnacle"]["before"]["CombinedDPS"]
        )
        conflict = compare_support_swaps(service, "main", ["Multishot I=Pierce II"])
        assert conflict["clear"]["trials"][0]["rejected"] == "support_family_conflict"
        with pytest.raises(ValueError, match="compatible"):
            compare_support_swaps(service, "main", ["Pierce I=nonexistent"])
        assert service.list_slots() == slots
        assert service.export_build(fmt="xml") == before
        service.create_character("Sorceress", level=80, slot="direct")
        service.set_gem_links(
            ["Spark 18/0", "Rapid Casting II", "Controlled Destruction"], slot="direct"
        )
        service.set_config(
            values={"enemyIsBoss": "Pinnacle"}, custom_mods="+200 to all Attributes", slot="direct"
        )
        boss = result["pinnacle"]
        final = service.inspect_build("direct")["raw_pob_stats"]
        for stat in ("Speed", "CombinedDPS", "ManaPerSecondCost", "ReqDex"):
            assert boss["before"][stat] + boss["trials"][-1]["delta"][stat] == pytest.approx(
                final[stat]
            )


def test_missing_flask_and_mana_are_unknown() -> None:
    assert (
        _metrics({"ManaPerSecondCost": 90, "ManaRegenRecovery": 10})["FlaskUsesPerMinute"] is None
    )
    assert _metrics({"ManaPerFlask": 310})["ManaDeficitPerSecond"] is None


def test_current_refund_matches_pob2_tree_and_level() -> None:
    misc = (get_pob2_paths().src_dir / "Data/Misc.lua").read_text(encoding="utf-8")
    curve = re.search(r"data\.goldRespecPrices\s*=\s*\{([^}]+)", misc)
    assert curve and tuple(map(int, re.findall(r"\d+", curve[1]))) == GOLD_RESPEC_PRICES
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as service:
        service.load_build(REPO_ROOT / "benchmarks/fixtures/amazon_ice_shot.xml")
        char = service.inspect_build()["character"]
        service.create_character("Huntress", level=99, slot="target")
        service.set_gem_links(["Spark 18/0"], slot="target")
        safety = service.compare_slots("main", "target").swap_safety
        now = safety.refund_now
        assert now.character_level == char["level"] < 99
        assert now.refunded_ascendancy_points == len(safety.refund_ascendancy_ids) == 8
        assert now.refunded_passive_points == len(safety.refund_passive_ids) == 118
        assert now.total_gold_cost == (
            char["goldRespecPerPoint"] * 118 + char["ascendancyRespecPerPoint"] * 8
        )
        assert safety.attribute_shortfalls["Int"] == 130
        assert any("130 Int" in action for action in safety.actions)
        reverse = service.compare_slots("target", "main").swap_safety
        assert reverse.spirit_balance < 0
        assert any("Spirit" in action for action in reverse.actions)


def test_omen_break_even_cli_and_mcp() -> None:
    args = dict(
        base="Attuned Wand",
        lever="Exalted Orb",
        target="T1 Spell Damage",
        compare_omens=True,
        offline_prices=True,
    )
    data = crafting_tools.poe2_craft_odds(**args)
    out = CliRunner().invoke(
        app,
        [
            "craft",
            "odds",
            "--base",
            args["base"],
            "--lever",
            args["lever"],
            "--target",
            args["target"],
            "--offline-prices",
            "--compare-omens",
            "--json",
        ],
    )
    assert out.exit_code == 0, out.stdout
    assert json.loads(out.stdout)["choices"] == data["choices"]
    base, prefix, suffix, double = data["choices"]
    assert data["lowest_priced_safe_action"] == "no_omen"
    assert prefix["break_even_omen_ex"] == pytest.approx(
        base["expected_currency_ex"] * prefix["probability"] - base["step_ex"]
    )
    assert double["probability"] > base["probability"] > suffix["probability"] == 0
    assert suffix["expected_currency_ex"] is None
    assert prefix["best_ilvl"] == data["rules"]["target_unlock_ilvl"] == 80
    low = crafting_tools.execute_craft_odds(**args, ilvl=79)
    assert all(c["probability"] == 0 for c in low["choices"])
    assert low["lowest_priced_safe_action"] is None


def test_essence_fracture_and_missing_quotes(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("POE2BRAIN_PRICE_SNAPSHOT", raising=False)
    args = dict(base="Attuned Wand", compare_omens=True, offline_prices=True)
    essence = crafting_tools.execute_craft_odds(**args, lever="Perfect Essence of Sorcery")
    assert essence["rules"]["removes"] == 1
    assert essence["choices"][0]["probability"] == 1
    assert essence["choices"][0]["expected_currency_ex"] is None
    fracture = crafting_tools.execute_craft_odds(
        **args, lever="Fracturing Orb", target="T1 Spell Damage"
    )
    assert fracture["rules"]["excludes_desecrated"]
    assert fracture["choices"][0]["probability"] == 1 / fracture["rules"]["min_mods"]
    assert fracture["lowest_priced_safe_action"] is None
    with pytest.raises(ValueError, match="explicit omens"):
        crafting_tools.execute_craft_odds(
            **args, lever="Exalted Orb", omen="Omen of Sinistral Exaltation"
        )
