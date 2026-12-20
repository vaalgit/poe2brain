# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import json
import socket
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import get_pob2_dir
from poe2brain.mcp import common
from poe2brain.mcp.core_tools import poe2_module
from poe2brain.mcp.trade_tools import poe2_parse_item
from poe2brain.pob.slot_state import save_pob_slot_snapshot
from poe2brain.trade.import_text import parse_trade_text

EN = """Item Class: Rings
Rarity: Rare
Tempest Loop
Ruby Ring
--------
Item Level: 81
--------
+80 to maximum Life
Adds 10 to 20 Physical Damage to Attacks"""

CN = """物品类别：戒指
稀 有 度：稀有
风暴 命运
红玉戒指
--------
+80 生命上限
火焰抗性 +30%
一口价：15 崇高石"""


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("POE2BRAIN_NO_UPDATE_CHECK", raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("Trade text import must stay offline")

    monkeypatch.setattr(httpx.Client, "send", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(common, "get_trade_advisor", forbidden)
    monkeypatch.setattr(common, "get_economy_service", forbidden)
    monkeypatch.setattr("poe2brain.pob.bootstrap.bootstrap_pob2_runtime", forbidden)
    monkeypatch.setattr("poe2brain.knowledge.db.GamedataDB._run_sync", forbidden)
    monkeypatch.setattr("poe2brain.cli.common._background_check_and_auto_update", forbidden)


@pytest.mark.parametrize(
    "price, amount, currency",
    [
        ("Note: ~price 2.5 divine", 2.5, "divine"),
        ("~b/o 3 chaos", 3, "chaos"),
        ("Buyout Price:\n4 × Exalted Orbs", 4, "exalted"),
        ("Instant Buyout: 5 Divine Orb", 5, "divine"),
        ("标价：3神圣石", 3, "divine"),
        ("20 ex", 20, "exalted"),
        ("", None, None),
    ],
)
def test_single_offer(price, amount, currency):
    (row,) = parse_trade_text(f"{EN}\n--------\n{price}")
    assert row["error"] is None
    assert (row["price_amount"], row["price_currency"]) == (amount, currency)
    assert row["mod_lines"] == EN.splitlines()[-2:]
    if price:
        assert price not in row["pob_item_text"]
    else:
        assert "price_text" not in row


def test_flat_and_malformed_offers():
    flat = CN.replace("--------\n", "")
    rows = parse_trade_text(f"garbage\n{flat}\n{EN}\nPrice: 0 ex\n{EN}\nPrice: 2\n{EN}\n1d\n2d")
    assert len(rows) == 5
    assert rows[1]["base_type"] == "Ruby Ring"
    assert "火焰抗性 +30%" in rows[1]["raw_text"]
    assert rows[1]["mod_lines"] == ["+80 to maximum Life", "+30% to Fire Resistance"]
    assert rows[1]["error"] is None
    for row in (rows[0], *rows[2:]):
        assert row["error"] and row["price_amount"] is None
        assert row["rank"] is row["dps_delta"] is row["ehp_delta"] is None


def test_missing_runtime_and_malformed_input(monkeypatch, tmp_path):
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path / "absent"))
    assert "bootstrap" in poe2_parse_item(EN, slot="main")["error"]
    assert poe2_parse_item(EN)["base_type"] == "Ruby Ring"
    assert poe2_parse_item("bad paste", slot="main")["offers"][0]["error"]
    assert poe2_parse_item("", slot="main")["ok"] is False
    bad = EN.replace("+80 to maximum Life", "+88 to Invented Stat")
    (row,) = poe2_parse_item(bad, slot="main")["offers"]
    assert "Invented Stat" in row["error"] and row["rank"] is None


def test_missing_database_cannot_sync(monkeypatch, tmp_path):
    monkeypatch.setattr("poe2brain.knowledge.db.get_gamedata_db_path", lambda: tmp_path / "db")
    with pytest.raises(FileNotFoundError, match="SQLite DB"):
        parse_trade_text(CN)


async def test_real_batch_offline_cli_and_mcp(build_service, monkeypatch):
    code = (Path(__file__).parent / "fixtures/iceshot_code.txt").read_text().strip()
    slot = "import_text"
    monkeypatch.setenv("POE2_REALM", "cn")
    build_service.load_build(code, slot=slot)
    snapshot = save_pob_slot_snapshot(build_service, slot=slot)
    before = snapshot.read_bytes()
    too_high = EN.replace("Item Level: 81", "Requires: Level 99\n--------\nItem Level: 81")
    unknown = EN.replace("Ruby Ring", "Imaginary Base")
    pasted = "\n\n".join((CN, unknown, EN + "\nNote: ~price 2.5 divine", too_high, EN))
    result = CliRunner().invoke(
        app, ["trade", "import-text", "-", "--slot", slot, "--json"], input=pasted
    )
    assert result.exit_code == 0, result.output
    rows = json.loads(result.stdout)["offers"]
    cn, invalid, en, high, owned = rows
    assert cn["price_currency"] == "exalted" and cn["price_amount"] == 15
    assert en["price_currency"] == "divine" and en["price_amount"] == 2.5
    assert owned["price_amount"] is owned["price_currency"] is None
    assert en["dps_delta"] == owned["dps_delta"] > cn["dps_delta"]
    assert en["ehp_delta"] != cn["ehp_delta"]
    assert sorted([en["rank"], owned["rank"]]) == [1, 2] and cn["rank"] == 3
    assert "base" in invalid["error"] and "level" in high["error"]
    assert invalid["rank"] is high["rank"] is high["dps_delta"] is None
    monkeypatch.setenv("POE2_REALM", "international")
    assert "No PoB2 build" in poe2_parse_item(EN, slot=slot)["error"]
    save_pob_slot_snapshot(build_service, slot=slot)
    reply = await poe2_module(
        "call", "trade", "poe2_parse_item", {"item_text": pasted, "slot": slot}
    )
    assert json.loads(reply)["offers"] == rows
    assert snapshot.read_bytes() == before
