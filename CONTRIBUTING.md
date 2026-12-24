# 贡献指南（新增 Downfall 角色 PR 规范）

欢迎提交新 Downfall 角色的无头适配、训练配置与权重！为了保证多角色在同一词表下长期兼容且稳定可训，提交 PR 时请遵循以下规范。

## 1. 词表铁律：严格追加，禁止重排

* 本仓库维护唯一一份 `mod/vocab/vocab.json`（在原版 STS2 词表末尾追加 Downfall 词条）。
* 新增角色时，**必须在现有 `mod/vocab/vocab.json` 末尾继续追加**，禁止删除、重排或修改任何已有卡牌/遗物/能力/角色的 ID。
* 这样所有历史训练好的 `.pt` 权重都可以通过 `training/scripts/migrate_mod_vocab.py` 无损迁移到新词表，并在 `SpireAdvisorDownfall` 中共存热切换。
* **不需要修改伴生 Mod 代码**：`SpireAdvisorDownfallMain.cs` 与 `mod/py_hook/sitecustomize.py` 均从 `vocab.json` 动态读取角色 ID 与词表哈希；如需中文文件名别名，可在 `sitecustomize.py` 的 `_EXTRA_ALIASES` 中补充一行。

## 2. 版权与大文件规范

* **禁止提交** `sts2.dll`、`BaseLib.dll`、`Downfall.dll`、角色 `.dll`/`.pck` 及 `fair-localization-eng.json`。
* **禁止将 `.pt` 权重直接 commit 进 Git**；权重请在 PR 中附下载链接，合入后由维护者上传至 GitHub Releases。

## 3. 新角色 PR 必须附带的 3 项验收证据

在提交 PR 描述中，请贴出以下三项本地自检的输出摘要：

1. **200 局深层无头压测通过（0 崩溃 / 0 报错）**：
   ```powershell
   dotnet SpireHost.dll --fuzz --character <CHAR_ID> --ascension 10 --hp 999 --runs 200 --game-dir host/game --vocab-dir host/vocab_downfall
   ```
2. **观测信息泄漏自检通过（0 泄漏）**：
   ```powershell
   dotnet SpireHost.dll obs --selftest --character <CHAR_ID> --game-dir host/game --vocab-dir host/vocab_downfall
   ```
3. **迁移权重 0 步前向推理验证（`frame_problems = 0`）**：
   使用 `training/scripts/migrate_mod_vocab.py` 从原版 4M 底座迁移生成初始权重后，在无头环境中至少跑通 1 局完整前向推理且无帧结构异常。
