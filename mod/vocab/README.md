# Downfall 词表状态与演进说明（Vocabulary Status）

## 当前词表快照

* **基线游戏版本**：STS2 `v0.115.0` + Downfall `v0.1.29`
* **当前 `vocab_version`**：`6`
* **当前 `vocab_hash`**：`0x13925BB1`（`328358833`）
* **当前 `catalog_hash`**：`0x21320DE1`（`556928481`）
* **当前已收录的 Downfall 角色（`ID 11..18`）**：
  * `ID 11`：`HERMIT-HERMIT`（隐士 / Hermit）
  * `ID 12`：`AUTOMATON-AUTOMATON`（铜制机械人 / Automaton）
  * `ID 13`：`AWAKENED-AWAKENED`（觉醒者 / Awakened）
  * `ID 14`：`CHAMP-CHAMP`（第一勇士 / Champ）
  * `ID 15`：`GUARDIAN-GUARDIAN`（守护者 / Guardian）
  * `ID 16`：`HEXAGHOST-HEXAGHOST`（六火亡魂 / Hexaghost）
  * `ID 17`：`SLIMEBOSS-SLIME_BOSS`（史莱姆老大 / Slime Boss）
  * `ID 18`：`SNECKO-SNECKO`（异蛇 / Snecko）

## 词表规模变化（相较 `vocab_version = 5` 单隐士快照）

在严格保留原版（`0..10`）与隐士（`11`）全部既有索引不变的前提下，本快照追加了其余 7 个 Downfall 角色的词条：

| 类别 | 原条目数 | 现条目数 | 新增 |
| :--- | ---: | ---: | ---: |
| `card` | 815 | 1513 | +698 |
| `card_pool` | 16 | 23 | +7 |
| `character` | 12 | 19 | +7 |
| `enchantment` | 26 | 32 | +6 |
| `event` | 75 | 76 | +1 |
| `event_option_key` | 234 | 235 | +1 |
| `event_page` | 270 | 272 | +2 |
| `monster` | 124 | 139 | +15 |
| `potion` | 73 | 88 | +15 |
| `potion_pool` | 13 | 20 | +7 |
| `power` | 338 | 546 | +208 |
| `prompt_key` | 80 | 83 | +3 |
| `relic` | 332 | 401 | +69 |
| `relic_pool` | 13 | 20 | +7 |
| `rest_option` | 13 | 14 | +1 |
| `var_name` | 403 | 661 | +258 |

## 追加式治理与自动校验

1. **严格追加**：后续新增 Mod 版本或角色时，必须在当前 `mod/vocab/vocab.json` 末尾追加词条（`SpireHost --export-vocab <OUT_DIR> --merge mod/vocab/vocab.json`），禁止删除、重排或修改既有索引。
2. **无损权重迁移**：只要历史词条前缀不变，旧版词表上训练的权重（含原版 4M 底座与单隐士权重）均可通过 `training/scripts/migrate_mod_vocab.py` 跨 64 行对齐边界无损迁移至新版全量词表。
3. **强制自动校验**：修改 `mod/vocab/` 内任意文件后，必须运行以下命令并确认 `errors=0`：
   ```powershell
   python scripts/validate_vocab.py --baseline <old_vocab.json>
   ```
   脚本自动检查追加不变式、`vocab_hash` 与 `game_version` 跨文件一致性、`removal-ratings.json` 卡牌与初始打击/防御覆盖率、`mod/py_hook/sitecustomize.py` 角色动态发现以及仓库卫生。
