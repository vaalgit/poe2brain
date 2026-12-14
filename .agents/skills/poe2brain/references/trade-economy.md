# PoE2 Trade, Economy, Tablets & Relics

- **Currency:** Exalted=`1.0` (never Chaos); fetch via `poe2_currency_price` (never hardcode or default missing quotes to `0`) and surface snapshot freshness (`fetched_at` & `data_age_seconds`). Anchor quotes/`buy_price_ex` to `recommended_market_value_exalted`/`securable_median_exalted` (never `min_exalted` when `fixer_warnings` fire) and show Gold `fee`. Use `poe2_parse_item`/`price_check`/`triage_dump` (`poe2 trade/econ/wiki --help`).
- `poe2_currency_price("Gemini Bow", category="base")` samples uncorrupted normal ilvl 80+ listings. Use `poe2_trade_link` with explicit constraints for special bases. Report distinct sellers and the median of the cheapest sampled listings. Paste roll-sensitive uniques into `poe2_price_check` with `slot="main"` to include the PoB2 delta and verdict.
- `poe2 trade plan --slot main --budget 1d --json` scans equipped slots. Read `slot_ranking` for viable single swaps and `picks` for the best combination. For buy versus craft, pass `--buy-exalted live` to `poe2 craft plan` with the base, item level and target tiers.
- Use `poe2 trade parse --file item.txt` to resolve ru/ko/ja item and base names to English in EN/ZH clipboard text.
- Read hourly Exalted prices with `poe2_currency_price("Divine Orb", history=True, days=7)` or `poe2 econ history "Divine Orb" --days 7 --json`. Include source, league and timestamps.
- Check remaining requests and next available UTC time per GGG host and policy with `poe2_status(rate_limits=True)` or `poe2 econ rate-limits --json`.
- Save a paste with `poe2_triage_dump(items=..., track=True, compare_to="previous")` or `poe2 trade stash track --file dump.txt`. Use `stash history` and `stash diff --compare-to TIMESTAMP` for league totals and separate quantity and price effects.
- Replay Exalted prices with `poe2_market_scan(since="YYYY-MM-DD", date="YYYY-MM-DD", item="Divine")` or `poe2 econ replay [--since DATE] [item]`. Omit the item for movers and report actual archive dates.

## Shopping under a cap

- Use `poe2 trade link --category bow --max-price 50ex --max-level 75` or `poe2_trade_link` with `max_price` and `max_level`. An Exalted cap includes equivalent currencies. A suffix such as `2d` restricts the ask to Divine. Keep Gold fees separate.
- Capped gear defaults to uncorrupted offers sorted by a panel stat or weighted rolls. The capped `tri_res_life` preset scores Life plus twice total Resistance. Pass hard stat floors for mandatory rolls, `weighted_stats` for custom preferences or `sort="price_asc"` to compare by price.
- The public API samples by a leading stat when weighted sums require login. Open `prefilled_url` for the weighted search. With `fetch_sample`, compare `attribute_score`, `score_per_exalted`, `pareto_optimal` and `best_value` within the fetched sample.
- With a build, use `poe2_find_upgrades` to compare `best_under_cap_id` and `best_value_id` from PoB2 gain and effective cost. Refresh the winning ask before buying.

### Dedicated filters and weighting

`trade search` and `trade link` accept the same options. Try these examples with `--offline` to preview the full query.

```sh
poe2 trade search --preset phys_bow --min-pdps 200 --min-rune-sockets 1 --stat 'proj skills:1' --max-price 1000ex
poe2 trade search --category ring --stat 'life:40:150' --count-stat 'fire res:20' --count-stat 'cold res:20' --min-count 1 --not-stat 'light radius' --weight 'total res:2' --weight 'chaos res:3' --min-weight 90 --max-price 100ex --fetch-sample 3
poe2 trade link --category boots --from-build build.xml --max-price 100ex --json
```

- Use `--list-presets` for slot defaults and `--search-stats` to disambiguate rolls. Repeat `--stat` for mandatory bounds. MCP uses `stats`, `any_stats`, `min_any_match`, `exclude_stats`, `weighted_stats` and `min_weight`.
- `--min-sockets` counts all augment sockets. `--min-rune-sockets` counts augmentable ones. Use `--corrupted any` to include corrupted gear under a cap. `--online` selects in-person trades. `--buyout-only` and `--securable` select instant buyout.
- `from_build` accepts a PoB2 export or file. It measures balanced slot weights, prioritizes missing resistances and Spirit where applicable, and sets level and attribute limits. Verify an actual swap with PoB2. Explicit weights and bounds take precedence.
- Public match counts cover candidates. The exact weighted query is in `prefilled_url`. When all three public groups are needed for hard constraints, the sample uses those groups and applies weights locally.

## Direct Buyout & Whole-Market Scans

- `poe2_find_upgrades` with `req={"unique":"<English name>","level":N,"str":N,"dex":N,"int":N}` (CLI `--unique`, `--max-level/str/dex/int`) runs a wearable Instant Buyout search (no PoB2) and returns `buyout_steps`; `open_browser` (CLI `--open`) opens the results so the player clicks **Travel to Hideout** themselves — never automate the purchase.
- `weights` (`{"<mod text>": w}`; CLI `--weight "<mod>=<w>"`) scans the **whole** market past trade2's 100-id cap and returns `ranked` + price-sorted `value_frontier`. Markets above `--target` (default 300, `0`=off) are auto-tightened in weight order; report each `tightened` step. Use it whenever the user wants best value, not page 1.
- Hand over `shortlist_url` (one `?q=` link listing exactly the top `limit` picks, weighted-sum sorted) or a row's `item_url` (that seller at that price); paste them whole — they run in the player's logged-in browser.

## Multi-Slot Budget Plans

Use `poe2_plan_upgrades` to compare budgets against one offer set (reuse `listing_id` for dual-slot rings, report `constraints`/`rejection_counts`, refresh winning asks before buying). For CN/custom shortlists, pass `offers.json` (EN PoB2 text; optional `label`, `trade_url`, `required_level`, `price_amount`, `price_currency`, `gold_fee`):

```json
[{"slot":"Boots","listing_id":"my-boots-1","price_exalted":12,"item_text":"Rarity: RARE\nWind Stride\nStraw Sandals\nImplicits: 0\n25% increased Movement Speed\n+35% to Fire Resistance"}]
```

- For owned items omit `price_exalted` and use `poe2_plan_upgrades(offers=items, floors={"Life":4000})` or `poe2 trade plan --offers owned.json --floor Life=4000`. Custom floors replace resistance/EHP non-regression. Read `floor_checks` for the raw winner, binding constraints and fewest-slot repair.
- Per-item caps ("best 3 pieces at 1 Ex each"): `poe2_plan_upgrades(equip_slots=[...], per_item=1, objective="defence")` or `poe2 trade plan --equip-slot Helmet --equip-slot Gloves --per-item 1 --objective defence`. Each round re-measures PoB2 slot weights on a scratch build already wearing the earlier tentative buys (a capped resistance stops being weighted on the next slot), runs the native discovery, and equips the best measured listing. The ascent's picks plus the top single-item gains then go through the normal joint search. Report `offer_source.rounds` and `ascent_picks`; calibrate the PoB2 build to the in-game panel first or the weights are wrong.

## Links, Regex, Arbitrage, Tablets & Relics

- Use `poe2 wiki atlas --mechanic Breach --points 6` or `poe2_tablet_plan(mode="atlas", mechanics=["Breach"], points=6)` for biome and mechanic plans. Pass `targets` for shortest paths and `atlas_points` to `poe2_farming_strategy` for per-loop plans.
- Build a vendor regex with `poe2 wiki regex --from-build --slot main --equip-slot Boots`. Use `--include-unfinished` on live `trade upgrades` or `trade plan` to compare expected finishing costs.
- `poe2_trade_link` (`list_presets`/`search_stats`; CN filter guide on CN) and `poe2_regex` (waystone hazard avoidance is opt-in).
- Quote each leg with `poe2 econ chain Exalted Divine Chaos Exalted --budget 1d`. Check stock and report Gold fees separately.
- **Alva & Boss EV:** Post async limit orders; size bulk legs in Divine/Chaos for Gold efficiency (`profit_ex_per_10k_gold`). Use `poe2 econ bosses` for entry cost vs `expected_drop_ev_ex`.
- **Tablets & Relics:** `poe2_tablet_plan` (3 Map Device slots; live `1.0.0` rules via `poe2_explain_mechanic`), `poe2_relic_plan` (75% Honour Res cap; Ward damage drains Honour in Sekhemas).
