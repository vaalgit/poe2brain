# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline guidance, community provenance and live MCP schema contracts."""

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import jsonschema
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.http import Poe2HttpClient
from poe2brain.knowledge import community
from poe2brain.mcp import common
from poe2brain.mcp.knowledge_tools import poe2_search_knowledge, poe2_status
from poe2brain.mcp.pob_tools import poe2_pob_compare
from poe2brain.models.builds import BuildStats
from poe2brain.pob.guide_importers import parse_guide_text
from poe2brain.pob.service import BuildService


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_LANG", "en")


def test_guide_names_and_ambiguity():
    guide = parse_guide_text(
        "Use 冰霜射击 and Rapid Attacks II\n"
        "銳眼 with 獵首\nTake Chaos Inoculaton and 秘术激荡\n"
        "Ice Shot\nIngenuity\nSpark or Arc\nSkip Blood Magic\nUnknown xyz\n"
        "Rapid Attacks III"
    )
    found = {m["name"]: m for m in guide["requirements"]}
    assert {name: m["kind"] for name, m in found.items()} == {
        "Ice Shot": "gem",
        "Rapid Attacks II": "gem",
        "Deadeye": "ascendancy",
        "Headhunter": "unique",
        "Chaos Inoculation": "keystone",
        "Arcane Intensity": "notable",
    }
    assert found["Ice Shot"]["confidence"] == 1
    assert found["Ice Shot"]["mention"] == "冰霜射击"
    assert 0 < found["Chaos Inoculation"]["confidence"] < 1
    assert [r["text"] for r in guide["ambiguous_lines"]] == [
        "Ingenuity",
        "Spark or Arc",
        "Skip Blood Magic",
        "Unknown xyz",
        "Rapid Attacks III",
    ]
    choices = guide["ambiguous_lines"][0]["candidates"]
    assert {c["kind"] for c in choices} == {"unique", "notable"}
    assert parse_guide_text("Unique: Ingenuity")["requirements"][0]["kind"] == "unique"
    with pytest.raises(ValueError, match="empty"):
        parse_guide_text(" \n ")


def test_guide_compares_only_character(tmp_path, monkeypatch):
    service = BuildService(bridge=Mock())
    inspect_build = Mock(
        return_value={
            "stats": BuildStats(
                ascendancy_name="Deadeye",
                keystones=["Chaos Inoculation"],
                notables=["Arcane Intensity"],
                full_dps=125,
                total_ehp=432,
            ),
            "items": [
                {"rarity": "UNIQUE", "name": "Headhunter, Heavy Belt", "baseName": "Heavy Belt"}
            ],
            "skills": {
                "socketGroups": [
                    {
                        "enabled": True,
                        "gems": [
                            {"name": "Ice Shot", "enabled": True},
                            {"name": "Spark", "enabled": False},
                        ],
                    }
                ]
            },
        }
    )
    monkeypatch.setattr(service, "inspect_build", inspect_build)
    monkeypatch.setattr(common, "get_build_service", lambda: service)
    load = Mock()
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", load)
    text = "Deadeye: Ice Shot + Spark\n猎首\nChaos Inoculation, Arcane Intensity\nIngenuity"
    result = poe2_pob_compare(guide_text=text)["target_checklist"]
    load.assert_called_once_with(service, slot="main", require_existing=True)
    inspect_build.assert_called_once_with("main", include_item_raw=True)
    assert result["current_dps"] == 125 and result["hard_warnings"]
    for field in ("target_slot", "target_dps", "target_ehp", "mutation_roi", "config_diff"):
        assert result[field] is None
    assert {r["name"]: r["met"] for r in result["requirements"]} == {
        "Ice Shot": True,
        "Headhunter": True,
        "Deadeye": True,
        "Chaos Inoculation": True,
        "Arcane Intensity": True,
        "Spark": False,
    }
    assert result["ambiguous_lines"][0]["text"] == "Ingenuity"

    path = tmp_path / "guide.txt"
    path.write_text(text, encoding="utf-8-sig")
    cli = CliRunner().invoke(
        app, ["pob", "compare", "--guide-text", str(path), "--slot-a", "player", "--json"]
    )
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.stdout)["target_checklist"] == {**result, "current_slot": "player"}


@pytest.fixture
def wiki_http(monkeypatch):
    http = Mock()
    monkeypatch.setattr(Poe2HttpClient, "get_json", http)
    monkeypatch.setattr(community, "_next_request", 0)
    monkeypatch.setattr(community, "time", SimpleNamespace(monotonic=lambda: 10, sleep=Mock()))
    return http


def test_wiki_lookup_cache_and_cli(wiki_http, tmp_path: Path):
    page = {
        "title": "Chaos Inoculation",
        "extract": "Community text.",
        "revisions": [{"timestamp": "2026-10-01T10:00:00Z"}],
    }
    wiki_http.return_value = {"query": {"pages": [page]}}
    result = poe2_search_knowledge(query="CI", source="wiki")
    assert result["source"] == "wiki" and "not GGG" in result["source_label"]
    assert result["url"] == "https://www.poe2wiki.net/wiki/Chaos_Inoculation"
    assert result["extract"] == "Community text."
    assert result["revision_timestamp"] == "2026-10-01T10:00:00Z"
    assert wiki_http.call_args.args == ("https://www.poe2wiki.net/api.php",)
    params = wiki_http.call_args.kwargs["params"]
    assert params["titles"] == "CI" and params["rvprop"] == "timestamp"
    assert params["prop"] == "extracts|revisions" and params["redirects"] == "1"
    (cache,) = (tmp_path / "http").glob("*.json")
    envelope = json.loads(cache.read_text())
    envelope["cached_at"] = time.time() - 3590
    cache.write_text(json.dumps(envelope))
    cli = CliRunner().invoke(app, ["wiki", "community", "CI", "--json"])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.stdout)["extract"] == result["extract"]
    assert wiki_http.call_count == 1
    community.time.sleep.assert_not_called()
    envelope["cached_at"] = time.time() - 3601
    cache.write_text(json.dumps(envelope))
    community.execute_community_wiki("CI")
    assert wiki_http.call_count == 2
    community.time.sleep.assert_called_once_with(1)


def test_wiki_search_and_gaps(wiki_http):
    missing = {"query": {"pages": [{"missing": True}]}}
    wiki_http.side_effect = [
        missing,
        {"query": {"pages": [{"title": "Spirit", "extract": "Summary"}]}},
        missing,
        {"batchcomplete": True},
        {"error": {"info": "Bad title"}},
    ]
    hit = community.execute_community_wiki("how to reserve spirit")
    params = wiki_http.call_args.kwargs["params"]
    assert params["generator"] == "search" and params["gsrsearch"] == "how to reserve spirit"
    assert hit["extract"] == "Summary" and hit["revision_timestamp"] is None
    miss = community.execute_community_wiki("unmatched")
    assert miss["url"] is miss["extract"] is miss["revision_timestamp"] is None
    with pytest.raises(ValueError, match="Bad title"):
        community.execute_community_wiki("bad")
    assert poe2_search_knowledge(query="Spirit")["count"] > 0
    assert wiki_http.call_count == 5


@pytest.fixture(scope="module")
def schemas():
    return {t.name: t.inputSchema for t in asyncio.run(common.get_mcp_server("full").list_tools())}


@pytest.mark.parametrize(
    ("question", "intent", "last"),
    [
        ("Audit my level 86 build", "build_audit", "poe2_pob_fix_gaps"),
        ("Upgrade my boots for 35 ex", "gear_upgrade", "poe2_find_upgrades"),
        ("Upgrade gloves and boots for 5d", "gear_upgrade", "poe2_plan_upgrades"),
        ("What should I upgrade?", "gear_upgrade", "poe2_find_upgrades"),
        ("Craft an ilvl 82 Warmonger Bow with life", "crafting", "poe2_craft_plan"),
        ("Craft a Warmonger Bow with an Exalted Orb", "crafting", "poe2_craft_plan"),
        ("What are my crafting odds?", "crafting", "poe2_craft_plan"),
        ("Price my ring", "pricing", "poe2_price_check"),
        ("What is this worth?\nRarity: Rare\nRing", "pricing", "poe2_price_check"),
        ("神圣石多少钱", "pricing", "poe2_currency_price"),
        ("How do I level my build?", "leveling", "poe2_search_knowledge"),
        ("Find a Deadeye league starter", "league_start", "poe2_farming_strategy"),
        ("Make a loot filter", "filter", "poe2_filter_restyle"),
        ("Validate my.filter", "filter", "poe2_filter_validate"),
        ("Check my filter", "filter", "poe2_filter_validate"),
        ("What is spirit?", "knowledge", "poe2_search_knowledge"),
    ],
)
def test_plan_steps_match_registry(schemas, question, intent, last):
    plan = poe2_status(plan_for=question)
    assert plan == poe2_status(plan_for=question)
    assert plan["intent"] == intent and plan["steps"][-1]["tool"] == last
    for step in plan["steps"]:
        schema = schemas[step["tool"]]
        args, missing = step["arguments"], set(step["missing_inputs"])
        assert missing <= schema["properties"].keys()
        assert missing.isdisjoint(args)
        assert args.keys() <= schema["properties"].keys()
        # Complete only the inputs the plan explicitly asks the player to supply.
        supplied = {
            "base": "Warmonger Bow",
            "name": "Warmonger Bow",
            "ilvl": 82,
            "target": "life",
            "item_text": "Rarity: Rare\nRing",
            "equip_slot": "Boots",
            "max_exalted": 35,
            "filter_file_or_text": "example.filter",
        }
        jsonschema.validate({**args, **{k: supplied[k] for k in missing}}, schema)


def test_plan_arguments_and_cli():
    question = "Upgrade my boots for 35 ex"
    cli = CliRunner().invoke(app, ["plan", question, "--json"])
    assert cli.exit_code == 0, cli.output
    result = json.loads(cli.stdout)
    assert result == poe2_status(plan_for=question)
    audit, upgrade = result["steps"]
    assert audit["tool"] == "poe2_pob_audit"
    assert upgrade["arguments"] == {"slot": "main", "equip_slot": "Boots", "max_exalted": 35}
    assert poe2_status(plan_for="Price my ring")["missing_inputs"] == ["item_text"]
    craft = poe2_status(plan_for="Craft an ilvl 82 Warmonger Bow with life")
    assert craft["steps"][-1]["arguments"] == {
        "base": "Warmonger Bow",
        "ilvl": 82,
        "target": "life",
    }
    assert poe2_status(plan_for="Upgrade my gear")["missing_inputs"] == [
        "equip_slot",
        "max_exalted",
    ]
    odds = poe2_status(plan_for="Craft a Warmonger Bow with an Exalted Orb")["steps"][1]
    assert odds["arguments"] == {"base": "Warmonger Bow", "lever": "Exalted Orb"}
    assert odds["missing_inputs"] == ["ilvl", "target"]
    starter = poe2_status(plan_for="Find a Deadeye league starter")
    assert starter["steps"][0]["arguments"] == {"preset": "league_start", "ascendancy": "Deadeye"}
