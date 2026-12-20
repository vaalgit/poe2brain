# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""1.0 campaign rewards stored as hidden `QuestFlagRewardPassive*` passive nodes."""

from __future__ import annotations

import json

import pytest

from poe2brain.pob.quest_nodes import (
    QuestNode,
    QuestOption,
    backfill_character_quest_stats,
    load_quest_nodes,
    needs_quest_node_backfill,
    scan_quest_nodes,
)
from poe2brain.pob.wegame import wegame_bundle_to_pob2_xml

# A choice reward (parent) with two option nodes, plus two plain rewards.
FAKE = {
    1: QuestNode(1, "Winter Wolf", ("+10% to Cold Resistance",)),
    2: QuestNode(2, "Skull", ("+40 to Spirit",)),
    10: QuestNode(
        10,
        "Tattoo",
        (),
        (
            QuestOption(11, "Strength Tattoo", ("+5 to Strength",)),
            QuestOption(12, "Fire Tattoo", ("+5% to Fire Resistance",)),
        ),
    ),
    11: QuestNode(11, "Strength Tattoo", ("+5 to Strength",)),
    12: QuestNode(12, "Fire Tattoo", ("+5% to Fire Resistance",)),
}


def test_scan_reads_plain_rewards_and_ignores_regular_nodes() -> None:
    scan = scan_quest_nodes([1, 2, 999, "x"], nodes=FAKE)
    assert scan.node_ids == {1, 2}
    assert scan.lines == ["+10% to Cold Resistance", "+40 to Spirit"]
    assert scan.unresolved_choices == []


def test_scan_resolves_choice_from_allocated_option_or_override() -> None:
    by_option = scan_quest_nodes([10, 12], nodes=FAKE)
    assert by_option.lines == ["+5% to Fire Resistance"]
    assert by_option.node_ids == {10, 12}

    by_override = scan_quest_nodes(
        [10], {"10": {"stats": ["+5 to Strength"]}}, nodes=FAKE
    )
    assert by_override.lines == ["+5 to Strength"]

    unknown = scan_quest_nodes([10], {"10": None}, nodes=FAKE)
    assert unknown.lines == []
    assert unknown.unresolved_choices == ["Tattoo"]

    orphan_option = scan_quest_nodes([11], nodes=FAKE)
    assert orphan_option.lines == ["+5 to Strength"]


def test_backfill_only_when_quest_stats_is_the_1_0_shape() -> None:
    assert needs_quest_node_backfill(None)
    assert needs_quest_node_backfill(["59 Broken Boss Faces"])
    assert not needs_quest_node_backfill(["+10% to Cold Resistance"])


def test_backfill_character_payload_in_place(monkeypatch: pytest.MonkeyPatch) -> None:
    import poe2brain.pob.quest_nodes as qn

    monkeypatch.setattr(qn, "load_quest_nodes", lambda db_path=None: FAKE)
    payload = {
        "character": {
            "passives": {"hashes": [1, 2, 500], "quest_stats": ["3 Broken Boss Faces"]}
        }
    }
    scan = backfill_character_quest_stats(payload)
    assert scan is not None
    assert payload["character"]["passives"]["quest_stats"] == [
        "3 Broken Boss Faces",
        "+10% to Cold Resistance",
        "+40 to Spirit",
    ]
    legacy = {"passives": {"hashes": [1], "quest_stats": ["+10% to Cold Resistance"]}}
    assert backfill_character_quest_stats(legacy) is None


def test_gamedata_db_has_1_0_quest_nodes_with_choice_options() -> None:
    nodes = load_quest_nodes()
    if not nodes:
        pytest.skip("gamedata DB without 1.0 quest-reward nodes")
    assert any("Cold Resistance" in s for n in nodes.values() for s in n.stats)
    assert any(len(n.options) >= 2 for n in nodes.values())


def test_wegame_bundle_quest_nodes_become_config_not_unknown_nodes() -> None:
    nodes = load_quest_nodes()
    plain = [n for n in nodes.values() if n.stats and "Resistance" in n.stats[0] and not n.options]
    if not plain:
        pytest.skip("gamedata DB without 1.0 quest-reward nodes")
    reward = plain[0]
    bundle = {
        "roleInfo": {"role": {"name": "任務節點", "level": 60, "class_name": "女獵手"}},
        "talentTree": {
            "talent_tree": {
                "hashes": [reward.node_id],
                "specialisations": {"set1": [], "set2": []},
                "skill_overrides": {},
                "quest_stats": ["1 Broken Boss Faces"],
            }
        },
        "equipments": {"equipments": []},
        "skills": {"skills": []},
        "jewels": {"jewels": []},
    }
    notes: list[str] = []
    xml, _name = wegame_bundle_to_pob2_xml(json.loads(json.dumps(bundle)), notes=notes)
    assert "unknown_passive_nodes" not in " ".join(notes)
    assert any(reward.name in n for n in notes)
    # The reward reaches PoB2 as a Config toggle once PoB2's quest list has it; an older
    # PoB2 runtime (before QuestRewards.lua listed the 1.0 rewards) has nothing to toggle.
    from poe2brain.i18n.catalog import get_locale_catalog

    listed = any(
        reward.stats[0] in f"{q.get('stat_text')} {q.get('options')}"
        for q in get_locale_catalog().quests
    )
    if not listed:
        pytest.skip("PoB2 runtime quest list predates this 1.0 reward")
    assert 'boolean="true"' in xml or 'string="' in xml
