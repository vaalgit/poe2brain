"""繁中 advanced-mode Ctrl+C parsing, and Forgemarks on a desecrated rare with kept lines."""

import pytest

from poe2brain.i18n.modifiers import normalize_zh_item_clipboard
from poe2brain.trade.item_parser import parse_clipboard_item

# A real 1.0 Traditional Chinese Ctrl+C (Alt held): essence fire, Ulaman desecration and
# two junk prefixes.
BELT_ZH = """物品種類: 腰帶
稀有度: 稀有
咒縛 綢帶
華麗腰帶
--------
需求: 等級 65
--------
物品等級: 82
--------
{ 固定詞綴 — 護符 }
減少12(15-10)%護符充能使用
{ 固定詞綴 — 護符 }
有2(1-2)個護符欄位
--------
{ 前綴 "豐饒的"(階層：1) — 生命 }
+177(160-179)最大生命
{ 前綴 "逐步之"(階層：3) — 護符 }
增加16(16-21)%護符效果持續時間
{ 前綴 "尖刺的"(階層：5) — 傷害,物理 }
14(11-16)至21(17-23)點物理荊棘傷害
{ 後綴 "哈斯特之"(階層：1) — 元素,冰冷,抗性 }
+42(41-45)%冰冷抗性
{ 已褻瀆 後綴 "烏拉曼之"(階層：1) — 元素,閃電,混沌,抗性 }
+13(13-17)%閃電和混沌抗性
{ 已工藝 後綴 "火山之"(階層：3) — 元素,火焰,抗性 }
+33(31-35)%火焰抗性
"""


def test_zh_advanced_headers_become_english_headers():
    out = normalize_zh_item_clipboard(BELT_ZH)
    assert '{ Desecrated Suffix Modifier "烏拉曼之" (Tier: 1) }' in out
    assert '{ Crafted Suffix Modifier "火山之" (Tier: 3) }' in out
    assert '{ Prefix Modifier "豐饒的" (Tier: 1) }' in out
    assert "{ Implicit Modifier }" in out
    # Inline rolls survive translation, as in the English advanced copy.
    assert "+177(160-179) to maximum Life" in out
    assert "14(11-16) to 21(17-23) Physical Thorns damage" in out
    assert "+42(41-45)% to Cold Resistance" in out


def test_zh_advanced_copy_parses_sides_and_domains():
    item = parse_clipboard_item(BELT_ZH)
    assert item.base_type == "Ornate Belt"
    assert (item.prefix_count, item.suffix_count) == (3, 3)
    by_domain = {m.domain.value: m.affix_side.value for m in item.mods if m.affix_side}
    assert by_domain["desecrated"] == "suffix"
    assert by_domain["crafted"] == "suffix"


@pytest.mark.parametrize("v2", [False, True])
def test_forgemark_offered_on_desecrated_rare_with_kept_lines(monkeypatch, v2):
    from poe2brain.crafting import next_step
    from poe2brain.mcp.crafting_tools import execute_craft_next

    prices = {"Incurable Hide": 100, "Chaos Orb": 10, "Orb of Annulment": 50}
    monkeypatch.setattr(next_step, "_resolve_currency_prices", lambda *a, **kw: (prices, {}, []))
    report = execute_craft_next(
        item_text=BELT_ZH,
        flex=["1:T10 Armour|T9 maximum Mana"],
        v2=v2,
        offline_prices=True,
        max_options=100,
    )
    assert report["prefix_count"] == 3 and report["suffix_count"] == 3
    assert report["has_desecrated"] and report["has_crafted"]
    marks = [o for o in report["options"] if o["lever_name"] == "Incurable Hide"]
    # Only the one junk prefix (thorns) can take the mark; suffixes are all kept.
    assert [o["action_label"] for o in marks] == ["Incurable Hide on unwanted prefix → reforge"]
    # Armour 5000 + Mana 4000 of 19800 level-35+ prefix weight left after Life and Charm Duration.
    assert marks[0]["hit_probability"] == pytest.approx(9000 / 19800, abs=0.01)
