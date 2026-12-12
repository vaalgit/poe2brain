from __future__ import annotations

from typing import Any

import pytest

from poe2brain.models.trade import TradeListing
from poe2brain.trade.scan import (
    mod_value,
    parse_weight_args,
    scan_trade_market,
    score_listing,
)
from poe2brain.trade.trade2_client import TradeSearchResponse

LVL = "explicit.stat_2162097452"
SPIRIT = "explicit.stat_1416406066"


def _listing(lid: str, price: float, mods: list[str]) -> TradeListing:
    return TradeListing(
        listing_id=lid,
        base_type="Stoic Sceptre",
        price_amount=price,
        price_currency="exalted",
        price_exalted=price,
        fee=1000,
        account_name="seller",
        mod_lines=mods,
    )


class FakeMarket:
    """250 listings priced 1..5 ex; trade2 returns at most 100 ids per search."""

    def __init__(self) -> None:
        self.items = {
            f"id{i}": _listing(
                f"id{i}",
                1.0 + (i % 5),
                [f"+{2 + (i % 2)} to Level of all Minion Skills", f"{i % 20}% increased Spirit"],
            )
            for i in range(250)
        }
        self.searches: list[dict[str, Any]] = []

    @staticmethod
    def _stat(row: TradeListing, stat_id: str) -> float:
        needle = "Level of all Minion" if stat_id == LVL else "increased Spirit"
        return next((mod_value(m) for m in row.mod_lines if needle in m), 0.0)

    def search(self, body, *, league, securable_only, sort):  # noqa: ANN001
        price = body["query"]["filters"]["trade_filters"]["filters"].get("price", {})
        lo, hi = price.get("min", float("-inf")), price.get("max", float("inf"))
        mins = {
            f["id"]: f.get("value", {}).get("min", 0)
            for g in body["query"]["stats"]
            for f in g["filters"]
        }
        hits = sorted(
            (
                lid
                for lid, row in self.items.items()
                if lo <= row.price_exalted <= hi
                and all(self._stat(row, sid) >= m for sid, m in mins.items())
            ),
            key=lambda lid: self.items[lid].price_exalted,
        )
        self.searches.append({"lo": lo, "hi": hi, "sort": sort, "total": len(hits)})
        qid = f"q{len(self.searches)}"
        return TradeSearchResponse(
            id=qid,
            result=hits[:100],
            total=len(hits),
            league=league,
            trade_url=f"https://example.invalid/{qid}",
        )

    def fetch(self, ids, *, query_id):  # noqa: ANN001
        def mods(lid: str) -> list[dict[str, str]]:
            return [
                {"description": m, "hash": "stat." + (LVL if "Minion" in m else SPIRIT)}
                for m in self.items[lid].mod_lines
            ]

        return [{"id": lid, "item": {"explicitMods": mods(lid)}} for lid in ids]

    def parse_listings(self, raw, *, league):  # noqa: ANN001
        return [self.items[row["id"]] for row in raw]


def _payload(max_ex: float) -> dict[str, Any]:
    return {
        "query": {
            "stats": [{"type": "and", "filters": [{"id": LVL, "value": {"min": 2}}]}],
            "filters": {"trade_filters": {"filters": {"price": {"max": max_ex}}}},
        },
        "sort": {"price": "asc"},
    }


def test_mod_value_and_weight_parsing() -> None:
    assert mod_value("+3 to Level of all Minion Skills") == 3
    assert mod_value("Allies in your Presence deal 12 to 21 added Attack Cold Damage") == 16.5
    assert parse_weight_args(["Level of all Minion Skills=30", "increased Spirit=1"]) == {
        "Level of all Minion Skills": 30.0,
        "increased Spirit": 1.0,
    }
    with pytest.raises(ValueError):
        parse_weight_args(["no equals sign"])
    row = _listing("x", 1, ["+3 to Level of all Minion Skills", "27% increased Spirit"])
    assert score_listing(row, {"level of all minion": 30, "increased spirit": 1}) == (
        117.0,
        {"level of all minion": 3.0, "increased spirit": 27.0},
    )


def test_scan_bisects_price_until_every_listing_is_collected() -> None:
    market = FakeMarket()
    report = scan_trade_market(
        market,  # type: ignore[arg-type]
        _payload(5.0),
        weights={"Level of all Minion Skills": 30, "increased Spirit": 1},
        league="Runes of Aldur",
        limit=5,
        target_listings=0,
    )
    assert report.complete is True
    assert report.market_matches == 250
    assert report.listings_scanned == 250
    # Walking the price axis needs about one search per 100 listings.
    assert len(market.searches) == 4
    best = report.ranked[0]
    assert best.score == max(score_listing(r, report.weights)[0] for r in market.items.values())
    prices = [r.listing.price_exalted for r in report.value_frontier]
    scores = [r.score for r in report.value_frontier]
    assert prices == sorted(prices) and scores == sorted(scores) and len(set(scores)) == len(scores)


def test_single_price_overflow_samples_top_by_stat_and_flags_incomplete() -> None:
    market = FakeMarket()
    for row in market.items.values():
        row.price_exalted = row.price_amount = 1.0
    report = scan_trade_market(
        market,  # type: ignore[arg-type]
        _payload(1.0),
        weights={"Level of all Minion Skills": 30},
        league="Runes of Aldur",
        target_listings=0,
    )
    assert report.complete is False
    assert {"stat." + LVL: "desc"} in [s["sort"] for s in market.searches]
    assert "Narrow filters" in report.coverage_note


def test_oversized_market_is_tightened_by_weight_order_before_scanning() -> None:
    market = FakeMarket()
    report = scan_trade_market(
        market,  # type: ignore[arg-type]
        _payload(5.0),
        weights={"Level of all Minion Skills": 30, "increased Spirit": 1},
        league="Runes of Aldur",
        target_listings=60,
    )
    assert report.original_market_matches == 250
    first = report.tightened[0]
    # Heaviest weight first, using the stat id read from the sampled listings' own mod hashes.
    assert (first.weight_key, first.stat_id, first.min_value) == (
        "Level of all Minion Skills",
        LVL,
        3,
    )
    assert first.matches_after == 125
    assert report.tightened[-1].matches_after <= 60
    assert report.market_matches == report.tightened[-1].matches_after
    assert all(
        score_listing(r.listing, report.weights)[1]["Level of all Minion Skills"] == 3
        for r in report.ranked
    )


def test_tightening_backs_off_when_a_step_leaves_too_few_listings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import poe2brain.trade.scan as scan_mod

    monkeypatch.setattr(scan_mod, "TIGHTEN_PERCENTILE", 0.99)
    market = FakeMarket()
    report = scan_trade_market(
        market,  # type: ignore[arg-type]
        _payload(5.0),
        weights={"increased Spirit": 1},
        league="Runes of Aldur",
        target_listings=240,
    )
    # >= 16% Spirit leaves 48 (< 25% of 240), so it backs off to >= 15% (60 listings).
    assert [(s.min_value, s.matches_after, s.applied) for s in report.tightened] == [
        (16.0, 48, False),
        (15.0, 60, True),
    ]
    assert report.market_matches == 60


def test_stat_too_strict_even_at_loosest_value_is_skipped_for_the_next_stat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import poe2brain.trade.scan as scan_mod

    monkeypatch.setattr(scan_mod, "MIN_FILL_RATIO", 0.7)
    market = FakeMarket()
    report = scan_trade_market(
        market,  # type: ignore[arg-type]
        _payload(5.0),
        weights={"Level of all Minion Skills": 30, "increased Spirit": 1},
        league="Runes of Aldur",
        target_listings=200,
    )
    applied = [(s.weight_key, s.min_value) for s in report.tightened if s.applied]
    # +3 minion levels would leave 125 (< 70% of 200), so Spirit narrows the market instead.
    assert applied == [("increased Spirit", 6.0)]
    assert report.tightened[0].weight_key == "Level of all Minion Skills"
    assert report.tightened[0].applied is False
    assert report.market_matches == 172


def test_scan_returns_one_shortlist_link_and_per_item_links() -> None:
    import json
    from urllib.parse import parse_qs, urlparse

    market = FakeMarket()
    weights = {"Level of all Minion Skills": 30, "increased Spirit": 1}
    report = scan_trade_market(
        market,  # type: ignore[arg-type]
        _payload(5.0),
        weights=weights,
        league="Runes of Aldur",
        limit=10,
        target_listings=0,
    )
    searches = len(market.searches)
    assert report.shortlist_url is not None
    url = urlparse(report.shortlist_url)
    assert url.path.endswith("/Runes%20of%20Aldur")
    body = json.loads(parse_qs(url.query)["q"][0])
    assert body["query"]["status"] == {"option": "securable"}
    group = body["query"]["stats"][-1]
    assert group["type"] == "weight"
    assert {f["id"]: f["value"]["weight"] for f in group["filters"]} == {LVL: 30, SPIRIT: 1}
    # The weakest of the 10 picks sets the floor, so the link lists exactly those top items.
    assert group["value"]["min"] == min(r.score for r in report.ranked)
    assert body["sort"] == {f"statgroup.{len(body['query']['stats']) - 1}": "desc"}
    above = [
        r for r in market.items.values() if score_listing(r, weights)[0] >= group["value"]["min"]
    ]
    assert len(above) >= len(report.ranked) == 10

    item = report.ranked[0]
    item_body = json.loads(parse_qs(urlparse(item.item_url).query)["q"][0])
    trade = item_body["query"]["filters"]["trade_filters"]["filters"]
    assert trade["account"] == {"input": "seller"}
    assert trade["price"]["max"] >= item.listing.price_exalted
    # Links are built from the scan itself: no extra trade2 searches.
    assert len(market.searches) == searches
