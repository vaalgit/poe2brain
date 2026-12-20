# Crafting decisions

1. Identify the base, item level, existing affixes and required tiers. Inspect the pool with `poe2 craft mods`. The best displayed tier is 1. Verify current Forgemark, Bloodmark, Resistance Flux, trap and Potent Liquid Contempt rules against synced text before choosing a lever.
2. Find the item level with `poe2_craft_sweetspot(base=..., target=...)`. Check `poe2_craft_odds` at that level with the intended lever, side restrictions, blocks and omens. Use `poe2_craft_omens(include_legacy=false)` to verify supported choices. Use `compare_omens=true` to compare expected currency cost and break-even prices for single omens. Keep missing quotes null. Distinguish exact odds from simulation.
3. Run `poe2_craft_plan` on the same base and targets. For alternatives use `v2=true`, `flex` and `jackpot`. Compare expected cost, tail risk and clicks against a finished item or pre-fractured base. Use `buy_exalted="live"` only with international market access. For cn set `offline_prices=true` and request local quotes.
4. For an existing item use `poe2_craft_next(item_text=..., target=...)`. Protect desirable rolls. Compare continuing, restarting and selling. Give a stop condition tied to the remaining budget. Check quality, catalysts and sockets before irreversible steps.
5. Use `poe2_scan_craft_profit` to shortlist opportunities. Recheck winning offers, input costs and liquidity. Report sample age and missing prices. For build impact run `poe2 craft orb-value` and check `unmodeled_mass`. Rehearse rolls with `poe2 craft practice`.

## Conquerors of Wraeclast · 1.0.0

Use `poe2_module(action="describe", module="craft")` for schemas. Call `poe2_craft_plan` with the actual `item_text` and `offline_prices=true` for a cached comparison. Quote the snapshot date. Missing material prices exclude the route. Keep a copy of the default result for comparison.

- **Forgemaster's Bench** (formerly Reforging Bench). On a rare item with no fractures, mark unwanted lines before revealing together. Greater and Perfect filter by minimum **modifier** levels 35 and 50. A revealed roll locks. Existing and newly rolled families block duplicates. Never recommend the Day 1 duplicate trick or Whittling a pending mark.
- **Upgrading** targets the next tier in the same family on inputs up to ilvl 35. **Bloodmark** replaces one suffix at most. Its exclusive roll has unknown weights. **Resistance Flux** can finish a tier when every possible source works. Check for a conflicting destination and protected rolls.
- **Practice** uses one-based line numbers. `poe2 craft practice apply demo '血色之铁' --mod-index 2` marks line 2. `poe2 craft practice apply demo reforge` reveals all. MCP uses `poe2_craft_next(session="demo", apply="血色之铁", mod_index=2)`, then `apply="reforge"`. Start the session first.

### [BV16hCDzKET9](https://www.bilibili.com/video/BV16hCDzKET9/) · 未修复前可用

Community-reported fracture transfer carries hotfix risk. Check the realm and latest fixes before spending. Leave `exploit_mode` off for intended mechanics. With an existing bow saved as `bow.txt`, compare the same command with and without the opt-in.

```sh
poe2 craft plan --base 'Gemini Bow' --item-file bow.txt --offline-prices --json \
  --target 'T1 increased Physical Damage' --target 'T1 Adds Physical Damage' --exploit-mode
```

For the filmed armour example, keep the +50% Armour-applies-to-Elemental-Damage **suffix**. Mark the two unwanted prefixes with Incurable Hide and the other suffix with Bloodvial of Eldra. On a marked hit, revealing all three locks four lines. Use `craft next --exploit-mode` for a priced continuation comparison when more targets are missing.

1. Preserve one target prefix with three expendable suffixes. From a suitable magic 1P/1S, use a compatible suffix Essence, then Dextral Exaltation + Exalted Orb. Confirm exactly four fracturable affixes. Desecration cannot count as the fourth.
2. Mark **all three** suffixes with Sanguine Iron or priced equivalents. Use Fracturing Orb **before** revealing. Add no other affix. In practice enable `--exploit-mode` for fracture and locked reveal.
3. Direct hit (25%) allows three ordinary Annuls. On a marked hit (75%), two Dextral Annulments with one Annul each leave the locked mark. Reforge to transfer to the sole eligible target and lock one random suffix. Pruning fewer saves cost but locks more slots. Mirror with Sinistral for a sole target suffix. Avoid side pruning on mixed slots.
4. Read `fracture_transfer` as an optional setup quote. Only `policy_steps` show the selected route. Check `transfer_branches` for conditional cleanup costs. The reported 100% concerns the target lock only, assumes the transfer still works, and gives no guarantee on later rolls. Stop on extra candidates or a changed bench result.
