# SpireAdvisorDownfall Agent 指令

本文件定义 `SpireAdvisorDownfall` 仓库的跨任务规则、架构边界与验证命令。

## 架构硬边界

- 禁止修改 `mods/SpireAdvisor/` 内的任何文件。所有对 `SpireAdvisor` 的扩展必须通过 `mod/` 中的独立伴生 Mod `SpireAdvisorDownfall` 在运行时挂钩实现。
- 修改 `mod/SpireAdvisorDownfallMain.cs` 时，必须在 Windows 路径拦截 `SpireAdvisor.Net.Win32ProcessLauncher.Launch` 注入环境变量，并在初始化末尾调用 `SpireAdvisor.Entry.Server.RequestRestart()`。`ManagedServer` 在 Windows 下忽略 `ProcessStartInfo.Environment`，且 `SpireAdvisor` 早于 `SpireAdvisorDownfall` 初始化。
- 新增伴生 Mod Harmony 补丁时，每个补丁必须使用独立的 `try/catch` 隔离。禁止让可选 UI 补丁异常阻断 `RequestRestart()`。
- 伴生 Mod 必须保持数据驱动。`mod/SpireAdvisorDownfallMain.cs` 与 `mod/py_hook/sitecustomize.py` 必须从 `mod/vocab/vocab.json` 动态读取词表哈希与 `ID >= 11` 的新增角色，禁止硬编码单一角色 ID。

## 词表与多角色协作

- 维护唯一一份 `mod/vocab/vocab.json`。新增词条时，必须在文件末尾严格追加，禁止删除、重排或修改既有原版（`0..10`）与已发布 Downfall `v0.1.29` 全部 8 个角色（`11..18`）的 ID。
- 修改 `mod/vocab/vocab.json` 后，必须同步更新 `mod/vocab/catalog.json`、`mod/vocab/removal-ratings.json` 与 `mod/vocab/README.md` 中的词表快照信息。
- 修改 `mod/vocab/` 内任意文件后，必须运行 `python scripts/validate_vocab.py --baseline <prev_vocab.json>` 并确认 0 报错。
- 从旧版前缀词表迁移已训练权重时，必须使用 `training/scripts/migrate_mod_vocab.py` 进行跨 64 行对齐边界的无损迁移。

## 版权、协议与仓库卫生

- 禁止提交游戏本体或第三方 Mod 二进制与版权文本，包括 `*.dll`、`*.pck`、`*.exe` 与 `fair-localization-eng.json`。
- 禁止将 `.pt` 模型权重提交到 Git 历史。模型权重与发布压缩包必须通过 GitHub Releases 分发。
- 本仓库采用 `MIT + NO CLAUDE License (MITNC-1.0)`（`LicenseRef-MITNC-1.0`）。修改文档或元数据时必须保留 `LICENSE` 原文。
- `README.md` 为中文主文档，`README_EN.md` 为英文镜像。更新模型能力矩阵或安装步骤时，必须同步更新两份文档。

## 已验证的构建与自检命令

- 编译并打包发布目录（Windows PowerShell）：
  ```powershell
  .\scripts\build_release.ps1 -Sts2GameDir "<STS2 安装目录>"
  ```
- 新增角色 PR 合入前，必须在本地验证以下三项并保留输出摘要：
  1. 200 局 A10 深层无头压测（0 崩溃 / 0 报错）：
     `dotnet SpireHost.dll --fuzz --character <CHAR_ID> --ascension 10 --hp 999 --runs 200 --game-dir host/game --vocab-dir <VOCAB_DIR>`
  2. 观测信息泄漏自检（0 泄漏）：
     `dotnet SpireHost.dll obs --selftest --character <CHAR_ID> --game-dir host/game --vocab-dir <VOCAB_DIR>`
  3. 迁移权重 0 步前向推理（`frame_problems = 0`）。

## Linux / Google Colab 训练约束

- 在 Ubuntu 24.04（含 Google Colab）运行无头 `SpireHost` 时，必须使用 `.NET 10` 运行时并设置 `DOTNET_ROLL_FORWARD=Major`，同时将 `host/game/0Harmony.dll` 替换为 `Lib.Harmony 3.0.0-rc.11`（`net10.0`）。`.NET 9` 在该环境下会触发 `SIGSEGV (rc=-11)`。
- 训练配置中必须保持 `max_pending_steps >= 1536`，避免长对局终局胜负标签被截断。
