# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoB2 1.0 tree, item, calculation and localized import regressions."""

from __future__ import annotations

import json
from xml.etree import ElementTree as ET

import pytest

from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.i18n.modifiers import canonical_item_modifier
from poe2brain.i18n.resolver import resolve_entity
from poe2brain.knowledge.tree import load_passive_tree
from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.service import BuildService
from poe2brain.pob.slot_state import build_diff
from poe2brain.pob.tree_ops import _build_passives
from poe2brain.pob.wegame import _resolve_gem_entry, wegame_bundle_to_pob2_xml
from poe2brain.trade.link_builder import search_trade_stats
from test_pob_1_0_overlay import (
    _connected_path_to_keystone,
    _minimal_pob_xml,
    _minimal_pob_xml_with_nodes,
)


def test_disconnected_ranger_start_and_item_set_precedence() -> None:
    tree = load_passive_tree(version="1_0")
    socket = tree.jewel_slots[0]
    start, *path = _connected_path_to_keystone(socket, "Ranger", tree_version="1_0")
    jewel = (
        "Rarity: UNIQUE\nSplit Personality\nRuby\nImplicits: 0\n"
        "Can Allocate Passive Skills from the Ranger's starting point"
    )
    xml = _minimal_pob_xml_with_nodes(
        tree_version="1_0", nodes=path, items=[(1, f"Jewel {socket}", jewel)]
    )
    root = ET.fromstring(xml)
    items = root.find("Items")
    spec = root.find("Tree/Spec")
    assert items is not None and spec is not None
    selected = items.find("ItemSet")
    assert selected is not None
    selected.set("id", "2")
    items.set("activeItemSet", "2")
    items.insert(1, ET.Element("ItemSet", id="1"))
    with Pob2Bridge(use_daemon=False) as bridge:
        svc = BuildService(bridge=bridge)

        def check(expected: bool) -> None:
            bridge.call("load_build_xml", {"xml": ET.tostring(root, encoding="unicode")})
            _, allocated, summary = _build_passives(svc, "main", None)
            assert summary["tree"]["alternateClassStartNodeIds"] == ([start] if expected else [])
            if expected:
                assert set(path) <= set(summary["tree"]["allocatedNodeIds"])
                assert start in allocated
                assert any(i["title"] == "Split Personality" for i in summary["items"])
            else:
                assert set(path).isdisjoint(allocated)

        check(True)
        items.set("activeItemSet", "1")
        check(False)
        binding = ET.SubElement(
            ET.SubElement(spec, "Sockets"), "Socket", nodeId=str(socket), itemId="1"
        )
        check(True)
        items.set("activeItemSet", "2")
        binding.set("itemId", "0")
        check(False)
        spec.remove(spec.find("Sockets"))
        items.append(selected.find("Slot"))
        items.remove(selected)
        check(True)
        root.remove(items)
        check(False)


@pytest.mark.parametrize("version,support", [("0_5", "Bone Shrapnel"), ("1_0", "Frozen Spite")])
def test_shield_main_skill_and_breakdown(version: str, support: str) -> None:
    shield = (
        "Rarity: UNIQUE\nDionadair\nSplintered Tower Shield\nImplicits: 1\n"
        "Grants Skill: Raise Shield\n65% increased Armour"
    )
    xml = _minimal_pob_xml(
        tree_version=version,
        class_name="Huntress",
        ascendancy_name="Amazon",
        items=[(1, "Weapon 2", shield)],
        skills=[("Fireball", [support])],
        config_inputs={"detonateDeadCorpseLife": ("number", "10000")},
    ).replace('mainActiveSkill="1"', 'mainActiveSkill="2"')
    with Pob2Bridge(use_daemon=False) as bridge:
        bridge.call("load_build_xml", {"xml": xml})
        result = bridge.call("get_build_summary", {})
        assert result["items"][0]["title"] == "Dionadair"
        assert support in str(result["skills"])
        assert "Raise Shield" in str(result["skills"])
        report = bridge.call("calc_breakdown", {"query": "AverageDamage"})
        assert report["activeSkillName"]
        assert report["matchedOutputs"][0]["value"] > 0


def test_diff_stable_across_insertion_orders() -> None:
    before = {"items": {}, "stats": {}, "skills": {}}
    after = {
        "items": {"Ring 2": ["A"], "Boots": ["B"]},
        "stats": {"Str": 3, "Dex": 1},
        "skills": {"2": "Spark", "1": "Arc"},
    }
    flipped = {k: dict(reversed(v.items())) for k, v in after.items()}
    assert json.dumps(build_diff(before, after)) == json.dumps(build_diff(before, flipped))


def test_trap_crafting_pool() -> None:
    with ModPoolEngine() as engine:
        base = engine.resolve_base("Basket Trap")
        assert base.poe2db_slug == "Traps"
        assert engine.get_mod_tiers(base.poe2db_slug)


def test_wegame_jewels_and_missing_mods() -> None:
    def jewel(index: int, name: str, line: str) -> dict:
        return {
            "socket_id": f"PassiveJewel_{index}",
            "jewel": {
                "name": "宝钻",
                "display_name": name,
                "rarity": 3,
                "mod_descriptions": [{"values": [line]}] if line else [],
            },
        }

    jewels = [
        jewel(
            0,
            "无根之源",
            "[passive_keystone_acrobatics|未知]范围内的天赋可以在\n未连结至天赋树的情况下配置",
        ),
        jewel(1, "妄想症", "配置 [DeliriumAnoint_Paragon|典范]"),
        jewel(2, "妄想症", ""),
    ]
    notes: list[str] = []
    xml, _ = wegame_bundle_to_pob2_xml({"jewels": {"jewel_data": jewels}}, notes=notes)
    root = ET.fromstring(xml)
    assert len(root.findall("Tree/Spec/Sockets/Socket")) == 3
    assert "Passives in Radius of Primal Hunger can be Allocated without being connected" in xml
    assert "Allocates Paragon" in xml
    assert sum("Megalomaniac" in note for note in notes) == 1
    for name, label in get_locale_catalog().build_names["class"].items():
        assert canonical_item_modifier(f"可以从{label}的起点配置天赋技能") == (
            f"Can Allocate Passive Skills from the {name}'s starting point"
        )


def test_1_0_wegame_support_gems_and_soul_core() -> None:
    catalog = get_locale_catalog()
    for cn, en in (
        ("弹道学", "Ballistics"),
        ("狂乱速攻", "Frantic Rapid Attacks"),
        ("元素汇流", "Elemental Confluence"),
    ):
        gem = _resolve_gem_entry({"baseType": cn, "support": True}, catalog, rename_map={})
        assert gem and gem[1:3] == (en, True)
    assert (
        resolve_entity("佳华尼的暴风灵核", category="augment") == "Jiquani's Soul Core of Squalls"
    )
    assert resolve_entity("穿膛", category="skill") == "Skewer"
    assert resolve_entity("Skewer", category="skill", target_locale="zh-CN") == "穿膛"
    assert resolve_entity("赤红之铁", category="currency") == "Crimson Iron"
    assert resolve_entity("阿多尼娅的自我之遗产", category="base_item") == "Legacy of Adonia's Ego"
    assert resolve_entity("巨灵币", category="base_item") == "Djinn Barya"
    assert resolve_entity("贪婪战书", category="base_item") == "Inscribed Ultimatum"
    assert resolve_entity("黄沙与死亡", category="skill") == "Sand and Death"
    assert resolve_entity("擁抱黑夜", category="passive") == "Embrace the Night"


@pytest.mark.parametrize(
    ("zh", "en"),
    [
        ("每有 2 级玩家等级，+3 闪避值", "Has +3 to Evasion Rating per 2 player levels"),
        ("每2玩家等級+2閃避值", "Has +2 to Evasion Rating per 2 player levels"),
        (
            "每有 2 级玩家等级，+1 能量护盾上限",
            "Has +1 to maximum Energy Shield per 2 player levels",
        ),
        ("每2玩家等級+1最大能量護盾", "Has +1 to maximum Energy Shield per 2 player levels"),
        ("每有 2 级玩家等级，+1 符文结界上限", "Has +1 to maximum Runic Ward per 2 player levels"),
        ("每2玩家等級+1最大符文保護", "Has +1 to maximum Runic Ward per 2 player levels"),
        (
            "每个镶嵌的插槽使全局护甲，闪避与能量护盾提高 5%",
            "5% increased Global Armour, Evasion and Energy Shield per Socket filled",
        ),
        ("获得等同于 8% 伤害的额外火焰伤害", "Gain 8% of Damage as Extra Fire Damage"),
        ("获得等同于8%伤害的额外所有元素伤害", "Gain 8% of Damage as Extra Damage of all Elements"),
        ("能量球上限提高 10%", "10% increased maximum Charges"),
        (
            "在场的友军获得等同于 5% 伤害的额外闪电伤害",
            "Allies in your Presence Gain 5% of Damage as Extra Lightning Damage",
        ),
        (
            "可被元素地面效果加持的风系技能视作被冰缓地面加持",
            "Wind Skills which can be boosted by Elemental Ground Surfaces count as being "
            "boosted by Chilled Ground",
        ),
    ],
)
def test_cn_stat_phrasings(zh: str, en: str) -> None:
    assert canonical_item_modifier(zh) == en


def test_trade_stat_same_id_in_both_locales() -> None:
    for label in ("获得等同于#%伤害的额外火焰伤害", "獲得等同於傷害#%的額外火焰傷害"):
        hits = search_trade_stats(label)
        assert hits[0].trade_ids == ["explicit.stat_3015669065"]


def test_unrecognised_character_gems_are_reported() -> None:
    payload = {
        "character": {
            "name": "ImportCheck",
            "class": "Witch",
            "level": 80,
            "passives": {
                "hashes": [],
                "specialisations": {},
                "quest_stats": [],
                "jewel_data": {},
                "skill_overrides": {},
            },
            "equipment": [],
            "jewels": [],
            "skills": [
                {"typeLine": "Unreleased Spell", "baseType": "Unreleased Spell"},
                {
                    "typeLine": "Fireball",
                    "baseType": "Fireball",
                    "properties": [],
                    "socketedItems": [
                        {
                            "baseType": "Unreleased Support",
                            "typeLine": "Unreleased Support",
                            "support": True,
                        }
                    ],
                },
            ],
        }
    }
    with Pob2Bridge(use_daemon=False) as bridge:
        result = BuildService(bridge=bridge).import_ggg_character_json(json.dumps(payload))
        assert result.level == 80
        assert "unknown_gem:Unreleased Spell" in result.unmodeled_1_0_elements
        assert "unknown_gem:Unreleased Support" in result.unmodeled_1_0_elements


def test_wegame_split_personality_retains_ranger_path() -> None:
    tree = load_passive_tree(version="1_0")
    socket = tree.jewel_slots[0]
    start, *path = _connected_path_to_keystone(socket, "Ranger", tree_version="1_0")
    bundle = {
        "roleInfo": {"role": {"class_name": "女巫", "level": 80}},
        "talentTree": {"talent_tree": {"hashes": path}},
        "jewels": {
            "jewel_data": [
                {
                    "socket_id": "PassiveJewel_0",
                    "jewel": {
                        "name": "Ruby",
                        "display_name": "人格分裂",
                        "rarity": 3,
                        "mod_descriptions": [{"values": ["可以从游侠的起点配置天赋技能"]}],
                    },
                }
            ]
        },
    }
    xml, _ = wegame_bundle_to_pob2_xml(bundle)
    with Pob2Bridge(use_daemon=False) as bridge:
        bridge.call("load_build_xml", {"xml": xml})
        result = bridge.call("get_build_summary", {})
        assert result["character"]["className"] == "Witch"
        assert result["tree"]["alternateClassStartNodeIds"] == [start]
        assert set(path) <= set(result["tree"]["allocatedNodeIds"])


def test_trade_stat_with_localized_anoint_option() -> None:
    hit = search_trade_stats("配置 典范", domain="enchant")[0]
    assert hit.trade_ids == ["enchant.stat_2954116742|20686"]
    assert hit.option_value == 20686
    assert search_trade_stats("配置 继承力量")[0].option_value == 46683


def test_trade_totals_are_not_item_or_quest_modifiers() -> None:
    assert search_trade_stats("+# 力量", domain="pseudo")[0].trade_ids == [
        "pseudo.pseudo_total_strength"
    ]
    assert canonical_item_modifier("+5 力量") == "+5 to Strength"


def test_conditional_passives_use_active_spec_before_evaluation_or_mutation() -> None:
    from poe2brain.pob.bridge import Pob2BridgeError

    with Pob2Bridge(use_daemon=False) as bridge:
        svc = BuildService(bridge=bridge)
        bridge.call("load_build_xml", {"xml": _minimal_pob_xml(tree_version="1_0")})
        graph, before, _ = _build_passives(svc, "main", None)
        assert 45422 not in graph.passive_ids
        assert not bridge.call("search_nodes", {"query": "Anger Management"})["nodes"]
        with pytest.raises(Pob2BridgeError, match="Oracle"):
            bridge.call("alloc_nodes", {"nodeIds": [5571, 45422]})
        for node, reason in [(45422, "Oracle"), (60267, "requires passive"), (15234, "variant")]:
            with pytest.raises(Pob2BridgeError, match=reason):
                bridge.call("diff_passive_nodes", {"addNodeIds": [node]})
            with pytest.raises(Pob2BridgeError, match=reason):
                bridge.call("simulate_what_if_fast", {"allocNodeIds": [node]})
        assert _build_passives(svc, "main", None)[1] == before

        xml = _minimal_pob_xml(tree_version="1_0", class_name="Druid", ascendancy_name="Oracle")
        root = ET.fromstring(xml)
        root.find("Tree/Spec").attrib.update(
            classId="11", classInternalId="11", ascendClassId="1", ascendancyInternalId="Druid1"
        )
        bridge.call("load_build_xml", {"xml": ET.tostring(root, encoding="unicode")})
        with pytest.raises(Pob2BridgeError, match="5571"):
            bridge.call("diff_passive_nodes", {"addNodeIds": [45422]})
        result = bridge.call("alloc_nodes", {"nodeIds": [45422, 5571]})
        assert result["allocated"] == [5571, 45422]
        unlocked, allocated, _ = _build_passives(svc, "main", None)
        assert {5571, 45422} <= allocated
        assert 45422 in unlocked.passive_ids and 45422 not in graph.passive_ids
        assert bridge.call("search_nodes", {"query": "Anger Management"})["nodes"][0]["id"] == 45422
        with pytest.raises(Pob2BridgeError, match="5571"):
            bridge.call("mutate_tree", {"removeNodeIds": [5571], "addNodeIds": [45422]})
        assert _build_passives(svc, "main", None)[1] == allocated
