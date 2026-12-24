# Training Pipeline (SpireNet + Downfall)

本目录存放将 [YuuLuo/spirenet](https://github.com/YuuLuo/spirenet) 适配到 STS2 v0.115.0 + Downfall 无头训练所需的补丁、脚本与配置。

## 目录说明

* `patches/spirenet_v0115_downfall.patch`：将 `YuuLuo/spirenet` 的 `SpireHost` 从 STS2 v0.114.0 升级至 v0.115.0，并扩展 `prepare_game_dir.py` 支持 `--mod-pck` / `--mod-dll` 的完整补丁。
* `host/ModBootstrap.cs`：在无头环境下加载 `BaseLib.dll`、`Downfall.dll` 与目标角色 `.dll`，通过 Harmony 屏蔽仅限 Godot 渲染层的初始化调用。
* `scripts/migrate_mod_vocab.py`：跨 64 行 Embedding 对齐边界与 `StaticPrior` MLP 维度扩展的无损权重迁移脚本，可将原版 4M 权重直接迁移到追加后的 Downfall 词表。
* `configs/`：单机 / Google Colab 训练配置模板（默认 `max_pending_steps = 1536`，避免长对局终局标签被截断）。
* `notebooks/`：Google Colab 一键续训与自动备份至 Google Drive 的 Notebook。

## Linux / Colab 运行提示

在 Ubuntu 24.04（如 Google Colab）上运行无头宿主时，`.NET 9` 运行时可能出现 `SIGSEGV (rc=-11)`：
* 安装 **`.NET 10` 运行时**并设置环境变量 `DOTNET_ROLL_FORWARD=Major`；
* 将 `host/game/0Harmony.dll` 替换为 `Lib.Harmony 3.0.0-rc.11`（`net10.0` 构建）。
