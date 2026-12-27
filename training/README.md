# Training Pipeline (SpireNet + Downfall)

本目录存放将 [YuuLuo/spirenet](https://github.com/YuuLuo/spirenet) 适配到 STS2 v0.115.0 + Downfall 无头训练所需的补丁、脚本与配置。

## 目录说明

* `patches/spirenet_v0115_downfall.patch`：将 `YuuLuo/spirenet` 的 `SpireHost` 从 STS2 v0.114.0 升级至 v0.115.0，并扩展 `prepare_game_dir.py` 支持 `--mod-pck` / `--mod-dll` 的完整补丁。
* `host/ModBootstrap.cs`：在无头环境下加载 `BaseLib.dll`、`Downfall.dll` 与目标角色 `.dll`，通过 Harmony 屏蔽仅限 Godot 渲染层的初始化调用。
* `scripts/migrate_mod_vocab.py`：跨 64 行 Embedding 对齐边界与 `StaticPrior` MLP 维度扩展的无损权重迁移脚本，可将原版 4M 权重迁移到统一 8 角色 Downfall 词表。
* `scripts/eval_report.py` / `scripts/test_eval_report.py`：单角色无头贪婪评测与中文/英文 Markdown 战报生成脚本及单元测试（自动传入 `--gamelog-games 0`）。
* `configs/`：Google Colab 训练配置模板（默认 `max_pending_steps = 1536`，避免长对局终局标签被截断）。
* `notebooks/`：Google Colab 一键续训、自动备份至 Google Drive 与评测的 Notebook。

## 搭建 `spirenet` 训练环境（文件落位）

1. 克隆 [YuuLuo/spirenet](https://github.com/YuuLuo/spirenet)，在仓库根目录应用补丁：
   ```bash
   git apply /path/to/SpireAdvisorDownfall/training/patches/spirenet_v0115_downfall.patch
   ```
2. 将关键文件复制到 `spirenet` 对应目录：
   * `training/host/ModBootstrap.cs` → `spirenet/host/SpireHost.Core/Boot/ModBootstrap.cs`
   * `mod/vocab/{vocab.json, catalog.json, removal-ratings.json}` → `spirenet/host/vocab_downfall/`
   * `training/configs/colab_*.toml` → `spirenet/py/configs/hosts/`
   * `training/configs/*-4m-colab.json` → `spirenet/py/configs/runs/`
   * `training/scripts/{migrate_mod_vocab.py, eval_report.py}` → `spirenet/py/scripts/`
3. 从本地 Steam 安装目录准备游戏与 Mod 资源，并生成初始可训练权重 `*-4m-init-trainable.pt`：
   * 先用 `migrate_mod_vocab.py` 将原版 4M EMA 权重无损迁移到 `host/vocab_downfall/vocab.json`（生成 `*-4m-init.pt`）；
   * 若需要直接作为 PPO `--resume-from` 起点，可用 `spire.train` 或导出脚本包装为包含 `model` / `ema` 字段的 `*-4m-init-trainable.pt`。

> **上游更新提示**：`spirenet_v0115_downfall.patch` 中 `ExpectedBundleSha256` 校验了当前合并本地化包的 SHA-256。若上游 *Slay the Spire 2* 或 Downfall 更新导致 `fair-localization-eng.json` 变化，请同步更新该哈希后再编译 `SpireHost`。

## Linux / Colab 运行提示

在 Ubuntu 24.04（如 Google Colab）上运行无头宿主时，`.NET 9` 运行时可能出现 `SIGSEGV (rc=-11)`：
* 安装 **`.NET 10` 运行时**并设置环境变量 `DOTNET_ROLL_FORWARD=Major`；
* 将 `host/game/0Harmony.dll` 替换为 `Lib.Harmony 3.0.0-rc.11`（`net10.0` 构建，Notebook 单元格 2 已通过 `.harmony_rc11` 标记自动处理）。
