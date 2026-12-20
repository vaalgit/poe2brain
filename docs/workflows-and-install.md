# Install and compare a build

## First run

Use `uvx --from poe2brain poe2 doctor` with the published 0.7.0 wheel.
For repeated use, install with `uv tool install poe2brain` and run `poe2 doctor`.
The package includes SQLite. Only calculation workflows need the PoB2 runtime.
Run `poe2 bootstrap pob2` once while online. Add `--cn` for the China mirrors.
If downloads fail, check `HTTPS_PROXY` and run `poe2 doctor --network`.

The [Homebrew formula](../Formula/poe2brain.rb) and [Scoop manifest](../bucket/poe2brain.json)
in this checkout install the public wheel. To install from a local checkout on Windows,
run `scoop install .\bucket\poe2brain.json`. The Homebrew formula is ready for a tap.
No separate tap release is required to use the uv commands above.

## Connect an AI client

The new setup options and workflows below require this source revision or a wheel built from it.
From the checkout, run `uv sync`, then preview the config for your client.

```bash
uv run poe2 setup-mcp --client claude-desktop --dry-run
```

Choose `claude-desktop`, `claude` (Claude Code), `cursor`, `codex`, `antigravity` or
`opencode`. Omit `--dry-run` to install and restart the client. The preview shows the
destination and the native JSON or TOML snippet. For OpenCode JSONC, merge the preview
into your existing `mcp` section. Automatic setup writes the standard JSON file.

## Compare clear and Pinnacle links

Load a build in `main`. Supply one or two exact support names from its main skill.
Try this example with a Spark build linked to Pierce I and Multishot I.

```bash
uv run poe2 pob supports --swap "Pierce I=Rapid Casting II" --swap "Multishot I=Controlled Destruction" --json
uv run poe2 pob compare --slot-a main --slot-b target --json --fields swap_safety
uv run poe2 craft odds --base "Attuned Wand" --ilvl 82 --target "T1 Spell Damage" --lever "Exalted Orb" --compare-omens --offline-prices --json
```

- `poe2_pob_supports(swaps=["Pierce I=Rapid Casting II", "Multishot I=Controlled Destruction"])` tries each replacement and the pair on a disposable copy. Each delta uses the original links under the same enemy preset. Other combat inputs stay fixed. CombinedDPS measures single-target damage. It cannot measure map clear time or projectile coverage. The highest DPS gain excludes unmet attribute, Spirit and per-use mana requirements. Check ongoing sustain separately. The flask estimate covers the regeneration deficit with passive charge income, excludes kills, leech and overflow, and assumes full recovery per use. Negative charge balance means passive income falls short.
- `poe2_pob_compare(slot_a="main", slot_b="target")` requires both slots. Use `swap_safety.refund_now` for the current level. The older `respec_estimate` quotes the higher level. Check the target weapon set, Spirit balance, missing attributes and actions before switching. Target stats assume the target level and gear. Intermediate gear changes may have different requirements.
- `poe2_craft_odds(compare_omens=True, ...)` compares one target and one lever with each applicable single omen. Expected currency cost divides step price by hit probability on identical starts. Supply a copied item with `--file` for its actual mod state. Synthetic fracture starts with one target at the minimum modifier count. A new base after a failed fracture costs extra. For synthetic Exalts, the search runs from target unlock and base drop level through the supplied ilvl. Missing market quotes stay null. A positive break-even price is the most the omen can cost while matching the no-omen average.

## 中文速查

已发布的 0.7.0 可用 `uvx --from poe2brain poe2 doctor` 自检。离线查资料无需下载 PoB2。要算伤害，联网运行一次 `poe2 bootstrap pob2 --cn`。

以下命令使用本分支源码。切到仓库目录运行 `uv sync`。用 `uv run poe2 setup-mcp --client opencode --dry-run` 预览路径和配置，去掉 `--dry-run` 写入，重启客户端。Claude 桌面版选 `claude-desktop`，Claude Code 选 `claude`。

上面的三条示例依次用于换辅助、洗点和做装。

- **清图和攻坚**。把 `--swap` 两侧改成主技能现有辅助和候选辅助的完整英文名。两组分别测单换和双换，原存档不变。清图数据指普通敌人单体伤害，不代表清图速度。药剂按回蓝缺口、单次回复和被动充能推算，未计击杀、偷取和溢出。充能净值为负时，单靠被动充能无法维持。
- **洗点**。把当前和目标存档分别放到 `main` 和 `target`。当前等级的金币预算看 `swap_safety.refund_now`。目标精魂、属性缺口按目标等级和当前选中的武器组计算，换装中间步骤需要另查。
- **做装**。预兆盈亏线按相同起始物品重复尝试计算，只含通货成本。锁词缀失败后换底材的费用另算。使用 `--file` 传入物品复制文本可代替模拟起点。没有报价时只看命中率和盈亏线。
