# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 1.0 campaign rewards stored as hidden passive nodes.

From 1.0.0, GGG records permanent campaign rewards (Head of the Winter Wolf +10% Cold
Resistance, the Spirit skulls, the Act 4 tattoos, ...) as hidden passive nodes whose
`stringId` starts with `QuestFlagRewardPassive`, allocated in the character's passive
`hashes`. The legacy `quest_stats` list that PoB2's importer reads now only carries
"Broken Boss Faces", and PoB2's own 1.0 tree omits these nodes. Importers that only read
`quest_stats` therefore drop every campaign reward and report the nodes as unknown.

This module reads those nodes from the synced gamedata DB and turns the allocated ones back
into reward stat lines, which the existing quest-config matchers already understand.
Choice rewards (tattoos, Venom Draught, Clan Relics, ...) only expose the parent node; the
chosen option comes from `skill_overrides` when the export fills it, else it is reported as
unresolved so the player can set it in PoB2's Config tab.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from poe2brain.config import get_gamedata_db_path

QUEST_NODE_PREFIX = "QuestFlagRewardPassive"
_BROKEN_FACES = re.compile(r"broken\s*boss\s*faces|brokenface", re.IGNORECASE)


@dataclass(frozen=True)
class QuestOption:
    node_id: int
    name: str
    stats: tuple[str, ...]


@dataclass(frozen=True)
class QuestNode:
    node_id: int
    name: str
    stats: tuple[str, ...]
    options: tuple[QuestOption, ...] = ()


@dataclass
class QuestNodeScan:
    """Quest-reward nodes found in a character's passive hashes."""

    node_ids: set[int] = field(default_factory=set)
    lines: list[str] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    unresolved_choices: list[str] = field(default_factory=list)


@cache
def _load(db_key: str) -> dict[int, QuestNode]:
    path = Path(db_key)
    if not path.is_file():
        return {}
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(passive_nodes)")}
        if not {"node_id", "string_id", "name", "stats_json"} <= cols:
            return {}
        opt_col = "options_json" if "options_json" in cols else "NULL"
        rows = conn.execute(
            f"SELECT node_id, string_id, name, stats_json, {opt_col} FROM passive_nodes "
            "WHERE string_id LIKE ?",
            (f"{QUEST_NODE_PREFIX}%",),
        ).fetchall()
    finally:
        conn.close()
    raw: dict[int, tuple[str, tuple[str, ...], dict[str, object]]] = {}
    for node_id, _sid, name, stats_json, options_json in rows:
        try:
            stats = tuple(str(s) for s in json.loads(stats_json or "[]"))
        except ValueError:
            stats = ()
        try:
            options = json.loads(options_json or "{}") or {}
        except ValueError:
            options = {}
        raw[int(node_id)] = (str(name or ""), stats, options if isinstance(options, dict) else {})
    nodes: dict[int, QuestNode] = {}
    for node_id, (name, stats, options) in raw.items():
        opts = tuple(
            QuestOption(int(oid), raw.get(int(oid), (str(oid), (), {}))[0],
                        raw.get(int(oid), ("", (), {}))[1])
            for oid in options
            if str(oid).isdigit()
        )
        nodes[node_id] = QuestNode(node_id, name, stats, opts)
    return nodes


def load_quest_nodes(db_path: Path | str | None = None) -> dict[int, QuestNode]:
    """`{node_id: QuestNode}` for every 1.0 campaign-reward node in the gamedata DB."""
    resolved = Path(db_path) if db_path is not None else get_gamedata_db_path()
    return _load(str(resolved))


def needs_quest_node_backfill(quest_stats: Iterable[object] | None) -> bool:
    """True when `quest_stats` is the 1.0 shape: nothing but Broken Boss Faces (or empty)."""
    return not any(
        str(line).strip() and not _BROKEN_FACES.search(str(line)) for line in quest_stats or []
    )


def _override_stats(override: object) -> tuple[str, ...]:
    if not isinstance(override, Mapping):
        return ()
    stats = override.get("stats")
    if isinstance(stats, Sequence) and not isinstance(stats, str):
        return tuple(str(s) for s in stats if str(s).strip())
    return ()


def scan_quest_nodes(
    hashes: Iterable[object],
    skill_overrides: Mapping[object, object] | None = None,
    *,
    nodes: Mapping[int, QuestNode] | None = None,
) -> QuestNodeScan:
    """Reward stat lines for the quest-reward nodes allocated in `hashes`."""
    catalog = load_quest_nodes() if nodes is None else nodes
    allocated: list[int] = []
    for raw in hashes:
        try:
            allocated.append(int(raw))  # type: ignore[call-overload]
        except (TypeError, ValueError):
            continue
    allocated_set = set(allocated)
    overrides = {str(k): v for k, v in (skill_overrides or {}).items()}
    parent_of = {opt.node_id: node.node_id for node in catalog.values() for opt in node.options}
    scan = QuestNodeScan()
    for node_id in dict.fromkeys(allocated):
        node = catalog.get(node_id)
        if node is None:
            continue
        scan.node_ids.add(node_id)
        if node_id in parent_of and parent_of[node_id] in allocated_set:
            continue  # the allocated parent reads this chosen option below
        if node.options:
            chosen = next((o for o in node.options if o.node_id in allocated_set), None)
            if chosen is not None:
                scan.lines.extend(chosen.stats)
                scan.resolved.append(f"{node.name}: {chosen.name}")
                continue
            stats = _override_stats(overrides.get(str(node_id)))
            if stats:
                scan.lines.extend(stats)
                scan.resolved.append(node.name)
            else:
                scan.unresolved_choices.append(node.name)
            continue
        if node.stats:
            scan.lines.extend(node.stats)
            scan.resolved.append(node.name)
    return scan


def backfill_character_quest_stats(character: dict[str, object]) -> QuestNodeScan | None:
    """Fill a GGG character payload's `passives.quest_stats` from its 1.0 quest-reward nodes.

    PoB2's ImportTab only reads `quest_stats`; on 1.0 that list holds just Broken Boss Faces,
    so every campaign toggle would import as missing. Mutates `character` in place and
    returns the scan, or None when nothing needed backfilling.
    """
    char = character.get("character") if isinstance(character.get("character"), dict) else character
    passives = char.get("passives") if isinstance(char, dict) else None  # type: ignore[union-attr]
    if not isinstance(passives, dict):
        return None
    quest_stats = passives.get("quest_stats")
    if quest_stats is not None and not isinstance(quest_stats, list):
        return None
    if not needs_quest_node_backfill(quest_stats):
        return None
    overrides = passives.get("skill_overrides")
    scan = scan_quest_nodes(
        passives.get("hashes") or [],
        overrides if isinstance(overrides, Mapping) else None,
    )
    if not scan.lines:
        return None
    passives["quest_stats"] = list(quest_stats or []) + scan.lines
    return scan
