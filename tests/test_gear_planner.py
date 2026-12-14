# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Per-item capped plans that re-measure PoB2 weights after each tentative buy."""

from __future__ import annotations

from typing import Any

import pytest

import poe2brain.trade.gear_planner as gp
from poe2brain.models.trade import BudgetOffer

BASE_COLD = 55


def _offer(slot: str, lid: str, *, life: int = 0, cold: int = 0, price: float = 1.0) -> BudgetOffer:
    return BudgetOffer(
        slot=slot,
        listing_id=lid,
        label=lid,
        price_exalted=price,
        item_text=f"life={life};cold={cold}",
    )


MARKET = {
    "Helmet": [_offer("Helmet", "H_cold", cold=20), _offer("Helmet", "H_life", life=30)],
    "Gloves": [
        _offer("Gloves", "G_cold", cold=20, life=5),
        _offer("Gloves", "G_life", life=40),
        _offer("Gloves", "G_pricey", life=500, price=9),
    ],
}


def _parse(text: str) -> tuple[int, int]:
    parts = dict(p.split("=") for p in text.split(";"))
    return int(parts["life"]), int(parts["cold"])


class FakeBridge:
    def __init__(self, svc: FakeService) -> None:
        self.svc = svc

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert method == "diff_items_batch"
        gear = self.svc.slots[params["slot"]]
        before = self.svc.ehp(gear)
        results = []
        for item in params["items"]:
            after = self.svc.ehp({**gear, item["targetSlot"]: item["itemText"]})
            results.append(
                {"id": item["id"], "ok": True, "before": {"TotalEHP": before},
                 "after": {"TotalEHP": after}}
            )
        return {"results": results}


class FakeService:
    """EHP = 1000 + life + 10 x cold resistance capped at 75."""

    def __init__(self) -> None:
        self.slots: dict[str, dict[str, str]] = {"main": {}}
        self.bridge = FakeBridge(self)
        self.deleted: list[str] = []

    @staticmethod
    def ehp(gear: dict[str, str]) -> float:
        life = sum(_parse(t)[0] for t in gear.values())
        cold = BASE_COLD + sum(_parse(t)[1] for t in gear.values())
        return 1000 + life + 10 * min(75, cold)

    def clone_slot(self, source: str, target: str) -> None:
        self.slots[target] = dict(self.slots[source])

    def delete_slot(self, slot: str) -> None:
        self.deleted.append(slot)
        self.slots.pop(slot, None)

    def equip_item(self, text: str, *, target_slot: str, slot: str) -> None:
        self.slots[slot][target_slot] = text


def _discover(svc: Any, trade: Any, *, slot: str, equip_slots: list[str], **_: Any):
    (equip_slot,) = equip_slots
    return list(MARKET[equip_slot]), {"searches": [{"market_matches": 3}]}


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    class Report:
        def model_dump(self, mode: str = "json") -> dict[str, Any]:
            return {"plans": []}

    def fake_plan(svc: Any, **kwargs: Any) -> Report:
        seen.update(kwargs)
        return Report()

    monkeypatch.setattr(gp, "plan_budget_upgrades", fake_plan)
    monkeypatch.setattr(gp, "_to_build_stats", lambda raw: raw)
    monkeypatch.setattr(gp, "_rejection", lambda before, after, custom_floors=False: None)
    return seen


def test_ascent_re_measures_after_capping_resistance(captured: dict[str, Any]) -> None:
    svc = FakeService()
    out = gp.plan_per_item_upgrades(
        svc,
        object(),  # type: ignore[arg-type]
        slot="main",
        equip_slots=["Helmet", "Gloves"],
        per_item_max=1.0,
        league="Standard",
        discover=_discover,
    )
    source = out["offer_source"]
    # The helmet caps cold, so the gloves' cold roll is worth almost nothing afterwards.
    assert source["ascent_picks"] == {"Helmet": "H_cold", "Gloves": "G_life"}
    ids = {o.listing_id for o in captured["offers"]}
    assert {"H_cold", "G_life"} <= ids
    assert "G_pricey" not in ids  # over the per-item cap
    assert captured["budgets"] == [2.0]
    assert svc.deleted == ["main__per_item_plan"]
    assert svc.slots["main"] == {}  # the original build is untouched


def test_combo_pool_keeps_ascent_pick_first_and_skips_losses() -> None:
    offers = [_offer("Gloves", lid) for lid in ("a", "b", "c", "d")]
    gains = {"a": 5.0, "b": 50.0, "c": -3.0, "d": 20.0}
    pool = gp.combo_pool(offers, gains, equipped="a", top=2)
    assert [o.listing_id for o in pool] == ["a", "b"]
    assert [o.listing_id for o in gp.combo_pool(offers, gains, equipped=None, top=5)] == [
        "b",
        "d",
        "a",
    ]


def test_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        gp.plan_per_item_upgrades(
            FakeService(), object(), slot="main", equip_slots=[], per_item_max=1.0,  # type: ignore[arg-type]
            league="Standard", discover=_discover,
        )
    with pytest.raises(ValueError):
        gp.plan_per_item_upgrades(
            FakeService(), object(), slot="main", equip_slots=["Helmet"], per_item_max=1.0,  # type: ignore[arg-type]
            league="Standard", rounds=0, discover=_discover,
        )


def test_slot_caps_per_slot_and_uncapped() -> None:
    assert gp.slot_caps(["Helmet", "Gloves"], 2) == {"Helmet": 2.0, "Gloves": 2.0}
    assert gp.slot_caps(["Helmet"], None) == {"Helmet": None}
    assert gp.slot_caps(["Helmet"], {"Gloves": 3, "Helmet": None}) == {
        "Helmet": None,
        "Gloves": 3.0,
    }
    with pytest.raises(ValueError):
        gp.slot_caps(["Helmet"], {"Helmet": -1})


def test_uncapped_slot_reaches_pricey_listing(captured: dict[str, Any]) -> None:
    out = gp.plan_per_item_upgrades(
        FakeService(),
        object(),  # type: ignore[arg-type]
        slot="main",
        equip_slots=["Gloves"],
        per_item_max={"Gloves": None, "Helmet": 1},
        league="Standard",
        discover=_discover,
    )
    ids = {o.listing_id for o in captured["offers"]}
    assert "G_pricey" in ids  # Gloves have no price limit
    assert out["offer_source"]["per_item_max_exalted"] == {"Gloves": None, "Helmet": 1.0}
    assert out["offer_source"]["ascent_picks"]["Gloves"] == "G_pricey"


def test_cli_per_item_parsing() -> None:
    from poe2brain.cli.trade_cmds import _parse_per_item

    assert _parse_per_item(None) is None
    assert _parse_per_item(["1"]) == "1"
    assert _parse_per_item(["any"]) == "any"
    assert _parse_per_item(["Gloves=3", "Helmet", "Boots="]) == {
        "Gloves": "3",
        "Helmet": None,
        "Boots": None,
    }


def _priced_query(price: dict) -> dict:
    return {"query": {"filters": {"trade_filters": {"filters": {"price": price}}}}}


class _RatesTrade:
    def __init__(self, divine: float | None) -> None:
        self.divine = divine

    def _resolve_currency_rates(self, league: str):
        return ({"divine": self.divine} if self.divine else {}), "test"


def test_exalted_cap_is_pinned_to_exalted_on_trade2() -> None:
    from poe2brain.trade.budget_offers import pin_exalted_price

    query = _priced_query({"max": 1.0})
    assert pin_exalted_price(query, _RatesTrade(120.0), "L") is None
    assert query["query"]["filters"]["trade_filters"]["filters"]["price"] == {
        "max": 1.0,
        "option": "exalted",
    }


def test_cap_of_a_divine_or_more_adds_a_divine_query() -> None:
    from poe2brain.trade.budget_offers import pin_exalted_price

    query = _priced_query({"max": 300.0})
    other = pin_exalted_price(query, _RatesTrade(120.0), "L")
    assert other is not None
    assert other["query"]["filters"]["trade_filters"]["filters"]["price"] == {
        "max": 2.5,
        "option": "divine",
    }
    assert query["query"]["filters"]["trade_filters"]["filters"]["price"]["option"] == "exalted"


def test_explicit_currency_or_missing_rates_are_left_alone() -> None:
    from poe2brain.trade.budget_offers import pin_exalted_price

    query = _priced_query({"max": 2, "option": "divine"})
    assert pin_exalted_price(query, _RatesTrade(120.0), "L") is None
    assert query["query"]["filters"]["trade_filters"]["filters"]["price"] == {
        "max": 2,
        "option": "divine",
    }
    assert pin_exalted_price(_priced_query({"max": 500.0}), _RatesTrade(None), "L") is None
