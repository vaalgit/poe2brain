# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Deterministic question routing. Planning never invokes the proposed tools."""

import inspect
import re
from typing import Any

from poe2brain.knowledge.db import GamedataDB
from poe2brain.mcp.catalog import handler
from poe2brain.pob.slots import normalize_slot_name

# Specific tasks take precedence over general references to builds or DPS.
_INTENTS = {
    "filter": r"filters?|neversink|过滤器|過濾器",
    "crafting": r"\bcraft(?:ing|s)?\b|\bslam\b|affix|mod odds|做装|制作|工艺",
    "gear_upgrade": r"upgrades?|upgrading|replace|better gear|gear swap|换装|装备提升",
    "pricing": r"pric(?:e|ing|es)|worth|how much|sell|value|估价|价格|多少钱",
    "league_start": r"league[ -]?start(?:er|ers)?|starter builds?|day[ -]?[01]|开荒|開荒",
    "leveling": r"\blevel(?:l?ing| up)?\b(?!\s*\d)|campaign|act [1-9]|\bquests?\b|练级|升级|剧情",
    "build_audit": r"audit|build|pob|dps|ehp|dying|surviv|defen[cs]e|体检|伤害|生存",
}
_SLOT = re.compile(
    r"\b(weapon(?: [12])?|main hand|offhand|gloves|boots|helm(?:et)?|belt|amulet|"
    r"ring(?: [12])?|body armou?r|chest)\b",
    re.I,
)
_BUDGET = re.compile(r"\b(\d+(?:\.\d+)?)\s*(ex(?:alted)?|d(?:iv(?:ine)?)?s?)\b", re.I)


def _catalog_name(question: str, category: str) -> str | None:
    with GamedataDB() as db:
        rows = db.query_all(
            """
            SELECT DISTINCT en_name, zh_name FROM entity_names
            WHERE category=? AND (instr(lower(?),lower(en_name)) OR instr(?,zh_name))
              AND (category != 'base_item' OR en_name IN (
                SELECT name FROM base_items WHERE is_live_poe2
                  AND item_class NOT LIKE '%Currency' AND item_class NOT LIKE '%Gem'
              ))
            ORDER BY length(en_name) DESC, en_name
            """,
            (category, question, question),
        )
    for name, zh in rows:
        if zh in question or re.search(
            r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", question, re.I
        ):
            return name
    return None


def execute_plan(question: str) -> dict[str, Any]:
    question = question.strip()
    if not question:
        raise ValueError("Provide a PoE2 question.")
    intent = next(
        (key for key, pattern in _INTENTS.items() if re.search(pattern, question, re.I)),
        "knowledge",
    )
    steps = []

    def add(tool: str, **inputs: Any) -> None:
        params = inspect.signature(handler(tool)).parameters
        arguments = {k: v for k, v in inputs.items() if v is not None}
        missing = [
            k
            for k, p in params.items()
            if k not in arguments and (p.default is p.empty or k in inputs)
        ]
        steps.append({"tool": tool, "arguments": arguments, "missing_inputs": missing})

    if intent in {"build_audit", "gear_upgrade"}:
        add("poe2_pob_audit", slot="main", full=True)
        if intent == "build_audit":
            add("poe2_pob_fix_gaps", slot="main", apply=False)
        else:
            slots = list(dict.fromkeys(normalize_slot_name(s) for s in _SLOT.findall(question)))
            budgets = [
                f"{n}d" if unit.lower().startswith("d") else float(n)
                for n, unit in _BUDGET.findall(question)
            ]
            if len(slots) > 1 or len(budgets) > 1 or (budgets and isinstance(budgets[0], str)):
                add(
                    "poe2_plan_upgrades",
                    slot="main",
                    equip_slots=slots or None,
                    budgets=budgets or None,
                )
            else:
                add(
                    "poe2_find_upgrades",
                    slot="main",
                    equip_slot=slots[0] if slots else None,
                    max_exalted=budgets[0] if budgets else None,
                )
    elif intent == "crafting":
        base = _catalog_name(question, "base_item")
        level = re.search(r"(?:ilvl|item level|物等)\s*[:=]?\s*(\d+)", question, re.I)
        ilvl = int(level[1]) if level else None
        mod = re.search(r'(?:target|with|for|roll)\s+["“]?([^?"”\n]+)', question, re.I)
        target = mod[1].strip() if mod else None
        currency = _catalog_name(question, "currency")
        if target and currency and currency.casefold() in target.casefold():
            target = None
        add("poe2_inspect_base", name=base, ilvl=ilvl)
        lever = {"lever": currency} if currency else {}
        add("poe2_craft_odds", base=base, ilvl=ilvl, target=target, **lever)
        add("poe2_craft_plan", base=base, ilvl=ilvl, target=target)
    elif intent == "pricing":
        currency = _catalog_name(question, "currency")
        if currency:
            add("poe2_currency_price", query=currency)
        else:
            item = re.search(
                r"^(?:Item Class|Rarity|物品类别|稀有度)[:：].*", question, re.M | re.S
            )
            text = item[0] if item else None
            add("poe2_parse_item", item_text=text)
            add("poe2_price_check", item_text=text)
    elif intent == "leveling":
        add("poe2_search_knowledge", category="quests", query="all")
        add("poe2_search_knowledge", category="milestones", query="campaign")
    elif intent == "league_start":
        ascendancy = _catalog_name(question, "ascendancy")
        filters = {"ascendancy": ascendancy} if ascendancy else {}
        add("poe2_ninja_search", preset="league_start", **filters)
        add("poe2_farming_strategy", stage="day1")
    elif intent == "filter":
        path = re.search(r"[\w./-]+\.filter\b", question, re.I)
        if re.search(r"validat|check|broken|fix|repair|修复|检查", question, re.I):
            add("poe2_filter_validate", filter_file_or_text=path[0] if path else None)
        else:
            add("poe2_filter_presets")
            add(
                "poe2_filter_restyle",
                source=path[0] if path else "semi_strict",
                base_only=True,
                look=question,
            )
    else:
        add("poe2_search_knowledge", query=question)
    return {
        "intent": intent,
        "steps": steps,
        "missing_inputs": list(dict.fromkeys(k for step in steps for k in step["missing_inputs"])),
    }
