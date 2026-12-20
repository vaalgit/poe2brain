# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from poe2brain.mcp import _MCP_TOOL_REGISTRY, get_mcp_server

_ARGUMENTS = {
    "build_review": {"pob_or_url": "https://example.org/build"},
    "league_starter": {"goal": "fast maps", "budget": "15 ex", "hardcore": "true"},
    "gear_upgrade": {"slot": "Boots", "budget_divines": "2.5"},
    "craft_plan": {"base": "Ruby Ring", "target_mods": "life, mana", "budget": "75 ex"},
}
_TOOLS = {
    "build_review": {"poe2_pob_load", "poe2_pob_audit"},
    "league_starter": {"poe2_ninja_search", "poe2_explain_mechanic"},
    "gear_upgrade": {"poe2_currency_price", "poe2_find_upgrades", "poe2_plan_upgrades"},
    "craft_plan": {"poe2_craft_plan"},
}
_FULL_TOOLS = {
    "build_review": {"poe2_pob_what_if"},
    "league_starter": {"poe2_ninja_snapshots"},
    "gear_upgrade": {"poe2_pob_eval_item"},
    "craft_plan": {"poe2_craft_odds", "poe2_craft_sweetspot"},
}


@pytest.mark.parametrize("profile", ["full", "core"])
async def test_mcp_prompts(profile: str) -> None:
    server = get_mcp_server(profile)
    async with create_connected_server_and_client_session(server) as client:
        prompts = (await client.list_prompts()).prompts
        assert {p.name for p in prompts} == _ARGUMENTS.keys()
        tools = {t.name for t in (await client.list_tools()).tools}
        reachable = set(tools)
        if profile == "core":
            result = await client.call_tool("poe2_module", {"action": "list"})
            for module in json.loads(result.content[0].text)["modules"]:
                reachable.update(module["tools"])
        assert reachable - {"poe2_module"} == {fn.__name__ for fn in _MCP_TOOL_REGISTRY}

        rendered = {}
        for prompt in prompts:
            name = prompt.name
            args = _ARGUMENTS[name]
            assert [a.name for a in prompt.arguments] == list(args)
            assert all(a.required for a in prompt.arguments)
            result = await client.get_prompt(name, args)
            (message,) = result.messages
            assert message.role == "user"
            assert message.content.type == "text"
            text = message.content.text
            rendered[name] = text
            assert len(text) <= 1200, name
            assert all(value.lower() in text.lower() for value in args.values())
            for phrase in (
                "never guess numbers",
                "cite tool outputs",
                "realm",
                "lang",
                "names_zh",
                "cn",
            ):
                assert phrase in text.lower()
            refs = set(re.findall(r"\bpoe2_\w+", text))
            assert refs <= reachable, refs - reachable
            assert ("poe2_module" in refs) == (profile == "core")
            assert _TOOLS[name] | {"poe2_status"} <= refs
            assert _FULL_TOOLS[name] <= refs

        assert "poe2_pob_audit(full=true)" in rendered["build_review"]
        assert "defense_layers" in rendered["build_review"]
        assert "Exalted=1.0" in rendered["gear_upgrade"]
        assert "hc_tank" in rendered["league_starter"]
        args = {**_ARGUMENTS["league_starter"], "hardcore": "false"}
        starter = await client.get_prompt("league_starter", args)
        assert "league_start" in starter.messages[0].content.text
