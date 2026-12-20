# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Read manually copied Trade2 offers without resolving exchange rates."""

from __future__ import annotations

import math
import re
from typing import Any

from poe2brain.i18n.modifiers import contains_cjk, normalize_zh_item_clipboard
from poe2brain.knowledge.db import GamedataDB
from poe2brain.trade.item_parser import (
    parse_clipboard_item,
    parsed_item_to_pob2_text,
    split_multi_item_clipboard_dump,
)
from poe2brain.trade.link_builder import _COMMON_EXCHANGE_SLUGS

_PRICE_LABEL = re.compile(
    r"^(?:(?:Note|备注|備註)\s*[:：]\s*)?"
    r"(?:~(?:price|b/o)\b|(?:asking |exact )?price\b|(?:instant )?buyout(?: price)?\b|"
    r"售价|价格|标价|一口价|直购价格?|定价|要价)\s*[:：]?\s*",
    re.I,
)
_AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*[×x]?\s*([^\d\s].*)", re.I)


def _extract_price(lines: list[str], row: dict[str, Any]) -> list[str]:
    item = []
    asks = []
    stream = iter(lines)
    for line in stream:
        label = _PRICE_LABEL.match(line)
        value = line[label.end() :] if label else line
        if label and not value:
            value = next(stream, "")
        match = _AMOUNT.fullmatch(value)
        unit = match[2].lower().replace(" orbs", " orb") if match else ""
        currency = _COMMON_EXCHANGE_SLUGS.get(unit)
        if not label and not currency:
            item.append(line)
            continue
        asks.append((value, float(match[1]) if match else None, currency))
    if not asks:
        return item
    row["price_text"] = " / ".join(ask[0] for ask in asks)
    _, amount, currency = asks[0]
    if len(asks) != 1:
        row["error"] = "Ambiguous price"
    elif not amount or not math.isfinite(amount) or not currency:
        row["error"] = "Invalid amount or unknown currency"
    else:
        row.update(price_amount=amount, price_currency=currency)
    return item


def parse_trade_text(text: str) -> list[dict[str, Any]]:
    # CN normalization uses the local catalog. Never let it start a database sync.
    GamedataDB(auto_sync=False).ensure_db()
    rows = []
    for index, block in enumerate(split_multi_item_clipboard_dump(text.lstrip("\ufeff")), 1):
        row: dict[str, Any] = dict(
            index=index,
            raw_text=block,
            price_amount=None,
            price_currency=None,
            rank=None,
            dps_delta=None,
            ehp_delta=None,
            error=None,
            warnings=[],
        )
        rows.append(row)
        try:
            lines = _extract_price([s.strip() for s in block.splitlines() if s.strip()], row)
            if not lines:
                raise ValueError("Missing item")
            # Flat browser text lacks the separator between nameplate and properties.
            head = normalize_zh_item_clipboard("\n".join(lines[:2])).splitlines()
            start = int(head[0].startswith("Item Class:"))
            if len(head) <= start or not head[start].startswith("Rarity:"):
                raise ValueError("Include the Rarity or 稀有度 header from Copy Item")
            rarity = head[start].split(":", 1)[1].strip().lower()
            if rarity not in ("normal", "magic", "rare", "unique"):
                raise ValueError("Expected equippable gear")
            end = start + (3 if rarity in ("rare", "unique") else 2)
            if len(lines) < end or "--------" in lines[:end]:
                raise ValueError("Incomplete name or base type")
            if len(lines) > end and lines[end] != "--------":
                lines = lines[:end] + [s for line in lines[end:] for s in ("--------", line)]
            item = parse_clipboard_item("\n".join(lines))
            row.update(
                name=item.name,
                base_type=item.base_type,
                required_level=item.requirements.level or None,
                mod_lines=[mod.raw_text for mod in item.mods],
                pob_item_text=parsed_item_to_pob2_text(item),
            )
            if not item.identified or (rarity != "normal" and not item.mods):
                raise ValueError("No identified affixes to evaluate")
            unresolved = [
                s for s in row["mod_lines"] if contains_cjk(s) or s in item.unrecognized_mods
            ]
            if unresolved:
                raise ValueError("Unrecognized modifiers: " + ", ".join(unresolved))
        except ValueError as exc:
            row["error"] = str(exc)
    return rows
