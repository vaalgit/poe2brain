# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for WeGame structural redesign: PassiveTree metadata, SQLite DDS/radii & subset-sum."""

from __future__ import annotations

import base64
import json
from contextlib import closing
from unittest.mock import patch
from xml.etree import ElementTree as ET

import httpx
import pytest

from poe2brain.http import Poe2HttpClient
from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.knowledge.tree import try_load_passive_tree
from poe2brain.pob import wegame
from poe2brain.pob.wegame import _quest_config_inputs, wegame_bundle_to_pob2_xml


def _make_icon_url(dds_path: str, leaf: str) -> str:
    payload = (
        base64.urlsafe_b64encode(json.dumps([25, 14, {"f": dds_path}]).encode())
        .decode()
        .rstrip("=")
    )
    return f"https://poecdn.game.qq.com/gen/image/{payload}/abc123/{leaf}.png"


def test_wegame_quest_subset_sum_exact_and_extensible() -> None:
    catalog = get_locale_catalog()
    expected = {
        30: {"questAct 1FreythornKing In The Mists"},
        40: {"questInterlude 3Kriar VillageLythara"},
        60: {"questAct 1FreythornKing In The Mists", "questAct 3Azak BogIgnagduk"},
        70: {"questAct 1FreythornKing In The Mists", "questInterlude 3Kriar VillageLythara"},
        100: {
            "questAct 1FreythornKing In The Mists",
            "questAct 3Azak BogIgnagduk",
            "questInterlude 3Kriar VillageLythara",
        },
    }
    for spirit_total, exp_vars in expected.items():
        inputs, _ = _quest_config_inputs([f"+{spirit_total} [Spirit|精魂]"], catalog.quests)
        enabled = {var for var, _typ, val in inputs if val == "true"}
        assert enabled == exp_vars

    extended_quests = [
        *catalog.quests,
        {
            "var": "questAct 5NewBoss",
            "info": "NewBoss",
            "kind": "permanent_stat",
            "stat_text": "+20 to Spirit",
            "options": [],
        },
    ]
    for total, exp_count in ((20, 1), (50, 2), (90, 3), (120, 4)):
        inputs, _ = _quest_config_inputs([f"+{total} [Spirit|精魂]"], extended_quests)
        enabled = {var for var, _typ, val in inputs if val == "true"}
        assert len(enabled) == exp_count
        if total in (20, 50, 90, 120):
            assert "questAct 5NewBoss" in enabled


def test_wegame_uses_passive_tree_metadata_sqlite_dds_and_jewel_radii() -> None:
    tree = try_load_passive_tree()
    adonia_icon = _make_icon_url(
        "2DItems/Weapons/OneHandWeapons/Wands/Uniques/CourtlyDiscord",
        "CourtlyDiscord",
    )
    bundle = {
        "roleInfo": {
            "role": {"name": "树元数据测试", "level": 92, "class_name": "武圣"},
        },
        "talentTree": {
            "talent_tree": {
                "hashes": [44683],
                "specialisations": {"set1": [], "set2": []},
                "skill_overrides": {},
                "quest_stats": ["+70 [Spirit|精魂]"],
            }
        },
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Weapon",
                    "name": "完全未知国服暗金名",
                    "baseType": "未知法杖基底",
                    "frameType": 3,
                    "ilvl": 82,
                    "icon": adonia_icon,
                    "explicitMods": [{"description": "[Spell|法术]伤害提高 40%"}],
                }
            ]
        },
        "skills": {"skills": []},
        "jewels": {
            "jewel_data": json.dumps(
                [
                    {
                        "socket_id": "PassiveJewel_0",
                        "jewel": {
                            "display_name": "深渊之愿",
                            "name": "宝钻",
                            "rarity": 3,
                            "level": 82,
                            "icon": _make_icon_url("2DItems/Jewels/RitualJewel", "RitualJewel"),
                            "mod_descriptions": [],
                        },
                    },
                    {
                        "socket_id": "PassiveJewel_1",
                        "jewel": {
                            "display_name": "不朽之恨",
                            "name": "永恒珠宝",
                            "rarity": 3,
                            "level": 82,
                            "icon": _make_icon_url(
                                "2DItems/Jewels/TimelessJewelAbyss", "TimelessJewelAbyss"
                            ),
                            "mod_descriptions": [],
                        },
                    },
                ],
                ensure_ascii=False,
            )
        },
    }

    xml_str, char_name = wegame_bundle_to_pob2_xml(bundle)
    assert char_name == "树元数据测试"

    root = ET.fromstring(xml_str)
    spec = root.find("./Tree/Spec")
    assert spec is not None
    if tree is not None:
        assert spec.attrib["treeVersion"] == tree.tree_version
        ma_info = tree.get_ascendancy("Martial Artist")
        assert ma_info is not None
        assert spec.attrib["classId"] == str(ma_info.class_index)
        assert spec.attrib["ascendClassId"] == str(ma_info.ascendancy_id)

    assert "Adonia's Ego" in xml_str
    assert "From Nothing" in xml_str
    assert "Radius: Small" in xml_str
    assert "Undying Hate" in xml_str
    assert "Radius: Very Large" in xml_str


def test_wegame_unknown_base_is_reported_instead_of_silently_guessed() -> None:
    from poe2brain.pob.wegame import _resolve_equipment_identity

    catalog = get_locale_catalog()
    gaps: list[str] = []
    _, _, ring_base = _resolve_equipment_identity(
        {"inventoryId": "Ring", "baseType": "未知测试戒指", "frameType": 2}, catalog, gaps
    )
    _, _, weapon_base = _resolve_equipment_identity(
        {"inventoryId": "Weapon", "baseType": "未知测试物品", "frameType": 2}, catalog, gaps
    )
    assert ring_base == catalog.default_base_by_class["Ring"]
    assert weapon_base == "未知测试物品"
    assert gaps == [f"未知测试戒指→{ring_base}（按类别近似）", "未知测试物品（无法识别）"]


def test_wegame_native_class_and_ascendancy_names() -> None:
    from poe2brain.pob.wegame import _resolve_class_and_ascendancy

    tree = try_load_passive_tree()
    assert tree is not None and tree.tree_version == "1_0"
    assert (len(tree.classes), len(tree.ascendancies)) == (10, 27)
    catalog = get_locale_catalog()
    expected = {name: (name, "") for name in tree.classes}
    expected.update({name: (asc.class_name, name) for name, asc in tree.ascendancies.items()})
    names = {name: name for name in expected}
    for category in ("class", "ascendancy"):
        names.update(catalog.zh_to_en_by_category[category])
    for name in ("Knight", "Master at Arms", "Assassin", "Infiltrator"):
        names[f"The {name}"] = name
    assert {"萬兵之主", "潛伏者", "魂靈行者", "深淵妖巫"} <= names.keys()
    for raw, canonical in names.items():
        gaps: list[str] = []
        assert _resolve_class_and_ascendancy(raw, catalog, tree, gaps) == expected[canonical], raw
        assert not gaps


def test_wegame_three_sets_and_one_gem_rename_lookup() -> None:
    bundle = {
        "roleInfo": {"role": {"class_name": "萬兵之主"}},
        "talentTree": {
            "talent_tree": {
                "hashes": [50042, 32805],
                "specialisations": {"set1": [32805], "set2": [8478], "set3": [49122, 999999]},
            }
        },
        "equipments": {
            "equipments": [
                {"inventoryId": "Weapon2", "baseType": "Wand"},
                {
                    "inventoryId": "Weapon3",
                    "baseType": "Wand",
                    "grantedSkills": [{"values": [["Level 1 Spark"]]}],
                },
                {"inventoryId": "Offhand3", "baseType": "Focus"},
            ]
        },
        "skills": {
            "skills": [
                {"baseType": "Spark"},
                {
                    "baseType": "Shockburst Shards",
                    "inventoryId": "Skill",
                    "socketedItems": [{"baseType": "Surprise Attack", "support": True}],
                },
            ]
        },
    }
    with patch.object(
        wegame, "_get_1_0_gem_reverse_rename_map", wraps=wegame._get_1_0_gem_reverse_rename_map
    ) as lookup:
        xml, _ = wegame_bundle_to_pob2_xml(bundle)
        lookup.assert_called_once_with()
    root = ET.fromstring(xml)
    spec = root.find("Tree/Spec")
    assert spec is not None and spec.get("ascendancyInternalId") == "Duelist1"
    assert spec.get("nodes") == "50042,32805,8478,49122"
    for ws, nid in enumerate(("32805", "8478", "49122"), 1):
        assert spec.get(f"weaponSet{ws}Nodes") == nid
        assert spec.find(f"WeaponSet{ws}").get("nodes") == nid
    assert "unknown_passive_nodes:1" in xml
    assert [s.get("name") for s in root.findall("Items/ItemSet/Slot")] == [
        "Weapon 1 Swap",
        "Weapon 1 Set 3",
        "Weapon 2 Set 3",
    ]
    skill = root.find("Skills/SkillSet/Skill")
    assert skill is not None and skill.get("slot") == "Weapon 1 Set 3"
    assert [skill.get(f"set{i}") for i in (1, 2, 3)] == ["false", "false", "true"]


def test_unresolved_links_preserve_context_and_annotations() -> None:
    unknown = {
        "baseType": "^1[Key|未知技能]\x00\n<&>",
        "properties": [{"name": "等级", "values": [["17 (最高)"]]}],
        "socketedItems": [
            {"typeLine": "元素穿透", "support": True},
            {"baseType": "新辅助", "properties": [{"name": "Quality", "values": [["+8%"]]}]},
        ],
    }
    bundle = {
        "notes": "第一行\n第二行 & <测试>",
        "skills": {
            "skills": [
                unknown,
                unknown,
                {"baseType": "独立技能"},
                {
                    "baseType": "Spark",
                    "inventoryId": "Skill",
                    "note": '保留 "注释"',
                    "socketedItems": [
                        {"baseType": "燃烧", "support": True, "note": "已知"},
                        {"baseType": "[词条](https://example.org)", "support": True},
                    ],
                },
            ]
        },
    }
    root = ET.fromstring(wegame_bundle_to_pob2_xml(bundle)[0])
    assert root.findtext("Notes").splitlines() == [
        "第一行",
        "第二行 & <测试>",
        "WeGame 未完整导入的技能连接",
        "未知技能 <&> L17 — 元素穿透 — 新辅助 Q8%",
        "独立技能",
        'Spark (保留 "注释") — 燃烧 (已知) — 词条',
    ]
    assert [(g.get("nameSpec"), g.get("note")) for g in root.findall(".//Gem")] == [
        ("Spark", '保留 "注释"'),
        ("Combustion", "已知"),
    ]
    assert "unknown_gem:词条" in root.find("Poe2Brain").get("unmodeled10Elements")


def test_wegame_skill_notes_are_bounded_by_codepoint() -> None:
    skills = [{"baseType": f"未知{i}" + "😀" * 200} for i in range(100)]
    xml, _ = wegame_bundle_to_pob2_xml({"skills": {"skills": skills}})
    notes = ET.fromstring(xml).findtext("Notes")
    assert len(notes) == 8192 and notes.endswith("…") and "😀" in notes


def test_granted_skills_keep_links_and_native_game_ids() -> None:
    bundle = {
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Boots",
                    "baseType": "Iron Greaves",
                    "grantedSkills": [{"values": [["等级 19 山岳之醒"]]}],
                }
            ]
        },
        "skills": {
            "skills": [
                {
                    "baseType": label,
                    "socketedItems": [
                        {"baseType": name, "support": True}
                        for name in ("无休晕眩", "元素穿透", "未知辅助")
                    ],
                }
                for label in ("大漠之沙", "天降巨锚", "山岳之醒")
            ]
        },
    }
    root = ET.fromstring(wegame_bundle_to_pob2_xml(bundle)[0])
    skills = root.findall(".//Skill")
    assert [s.find("Gem").get("gemId") for s in skills] == [
        "Metadata/Items/Gems/SkillGemAscendancySandOfTheSlums",
        "Metadata/Items/Gem/SkillGemAnchorDrop",
        "Metadata/Items/Gems/SkillGemMountainsWake",
    ]
    assert skills[-1].get("source") == "Item:1:Iron Greaves"
    for group in skills:
        assert [g.get("gemId") for g in group.findall("Gem")[1:]] == [
            "Metadata/Items/Gems/SupportGemOverpowerThree",
            "Metadata/Items/Gems/SupportGemElementalPenetration",
        ]
    assert root.findtext("Notes").splitlines()[1:] == [
        f"{name} — 无休晕眩 — 元素穿透 — 未知辅助" for name in ("大漠之沙", "天降巨锚", "山岳之醒")
    ]


def test_support_suffixes_preserve_exact_and_distinct_gem_readings() -> None:
    labels = ["元素穿透" + suffix for suffix in ("（辅）", "(辅)", "辅助", "輔助", "（輔）")]
    labels.extend(["連擊終結II（輔）", "朽坏", "衰敗", "元素汇流辅助", "大漠之沙（辅）"])
    skill = {
        "baseType": "元素汇流",
        "socketedItems": [{"baseType": n, "support": True} for n in labels],
    }
    xml, _ = wegame_bundle_to_pob2_xml({"skills": {"skills": [skill]}})
    assert [g.get("nameSpec") for g in ET.fromstring(xml).findall(".//Gem")] == [
        "Elemental Conflux",
        *(["Elemental Penetration"] * 5),
        "Combo Finisher II",
        "Decay",
        "Corrosion",
        "Elemental Confluence",
    ]
    assert "unknown_gem:大漠之沙（辅）" in xml


def test_triggered_gems_use_tw_base_aliases_without_shadowing_regular_gems() -> None:
    labels = ["鮮血新星", "埋藏之刃", "血肉塊", "穿刺利刃", "映月光束", "劇毒膿包", "Spark"]
    xml, _ = wegame_bundle_to_pob2_xml({"skills": {"skills": [{"baseType": n} for n in labels]}})
    root = ET.fromstring(xml)
    assert root.find("Notes") is None
    gems = root.findall(".//Gem")
    assert [g.get("nameSpec") for g in gems] == [
        "Blood Nova",
        "Buried Blade",
        "Flesh Chunks",
        "Impaling Blade",
        "Moonbeams",
        "Toxic Pustules",
        "Spark",
    ]
    assert gems[-1].get("gemId") == "Metadata/Items/Gems/SkillGemSpark"


def test_transient_wegame_retries_only_the_failed_endpoint(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.split("/")[-1]
        calls.append(endpoint)
        if endpoint == "GetSkills":
            code = [8000014, "8000014", "0"][calls.count(endpoint) - 1]
            return httpx.Response(200, json={"result": {"error_code": code}})
        return httpx.Response(200, json={"role": {"role_id": 1}})

    with (
        closing(Poe2HttpClient(sync_transport=httpx.MockTransport(respond))) as http,
        patch.object(wegame.time, "sleep") as sleep,
    ):
        bundle = wegame.fetch_wegame_bundle("a" * 20, http_client=http)
        assert wegame.fetch_wegame_bundle("a" * 20, http_client=http) == bundle
    assert calls == [
        "GetRoleInfo",
        "GetTalentTree",
        "GetEquipments",
        "GetSkills",
        "GetSkills",
        "GetSkills",
        "GetJewels",
        "GetRoleProfile",
    ]
    assert [call.args[0] for call in sleep.call_args_list] == [0.5, 1]


@pytest.mark.parametrize(
    ("status", "code", "timeout", "delays"),
    [
        (200, 8000014, 20, [0.5, 1, 1.5]),
        (200, 8000014, 0.1, []),
        (200, 8000015, 20, []),
        (503, 8000014, 20, []),
    ],
)
def test_wegame_error_and_timeout_limits(status, code, timeout, delays) -> None:
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"result": {"error_code": code}})

    with (
        closing(
            Poe2HttpClient(timeout=timeout, sync_transport=httpx.MockTransport(respond))
        ) as http,
        patch.object(wegame.time, "sleep") as sleep,
        pytest.raises(
            httpx.HTTPStatusError if status == 503 else ValueError,
            match=str(status if status == 503 else code),
        ),
    ):
        wegame._post_wegame_json(http, "GetSkills", {})
    assert [call.args[0] for call in sleep.call_args_list] == delays
    assert len(calls) == len(delays) + 1


def _companion_skill(label: str, spirit: str, supports: tuple[str, ...] = ()) -> dict:
    return {
        "baseType": label,
        "inventoryId": "SkillGem1",
        "properties": [
            {"name": "等级", "values": [["18", 0]]},
            {"name": "保留", "values": [[f"{spirit}% [Spirit|精魂]", 0]]},
        ],
        "socketedItems": [{"baseType": name, "support": True} for name in supports],
    }


def test_cn_companions_resolve_to_the_beast_pob2_lists() -> None:
    bundle = {
        "skills": {
            "skills": [
                _companion_skill("伙伴：泽廓尔，碾压者", "47.4", ("快速攻击 II", "狂怒 III")),
                _companion_skill("伙伴：恐牙野猪", "39"),
                _companion_skill("伙伴：拉达菲克，枯骨冠军", "32.1", ("忠诚",)),
                {"baseType": "跃击", "inventoryId": "SkillGem2"},
            ]
        },
        "roleProfile": {"skills": [{"name": "leap_slam", "total_dps": "900000"}]},
    }
    root = ET.fromstring(wegame_bundle_to_pob2_xml(bundle)[0])
    beasts = [b.get("id") for b in root.findall("./Build/BeastCompanion")]
    assert beasts == [
        "Metadata/Monsters/Quadrilla/QuadrillaBossMinion2",
        "Metadata/Monsters/GoreCharger/GoreCharger",
    ]
    skills = root.findall(".//Skill")
    first = [s.find("Gem") for s in skills]
    assert [g.get("nameSpec") for g in first[:2]] == [
        "Companion: Zekoa, the Headcrusher",
        "Companion: Diretusk Boar",
    ]
    assert first[0].get("skillMinion") == beasts[0]
    # A tamed rare keeps a random name: keep the link, but disabled so PoB2 does
    # not fill it with the first listed beast.
    assert skills[2].get("enabled") == "false"
    assert first[2].get("skillMinion") is None
    assert "companion_beast_unknown:拉达菲克，枯骨冠军" in root.find("Poe2Brain").get(
        "unmodeled10Elements"
    )
    # roleProfile only measures player hits; the supported companion is the main skill.
    assert root.find("Build").get("mainSocketGroup") == "1"


def test_live_export_gem_flagged_not_live_is_kept() -> None:
    bundle = {"skills": {"skills": [{"baseType": "圣焰羁绊", "inventoryId": "SkillGem1"}]}}
    root = ET.fromstring(wegame_bundle_to_pob2_xml(bundle)[0])
    assert root.find(".//Gem").get("nameSpec") == "Holyflame Link"
