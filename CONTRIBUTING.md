# 贡献指南（新增 Downfall 角色 PR 规范）

欢迎提交新 Downfall 角色的无头适配、训练配置与权重！为了保证多角色在同一词表下长期兼容且避免多人并发 PR 导致 ID 撞车，提交 PR 前请遵循以下流程。

## 1. 先开 Issue 认领，遵循统一词表规范

* 请先查看 **[mod/vocab/README.md](mod/vocab/README.md)** 了解当前 `mod/vocab/vocab.json` 的词表快照与哈希。
* **当前现状**：仓库中的 `mod/vocab/vocab.json` 已统一收录 **原版 STS2（`0..10`）+ Downfall `v0.1.29` 全部 8 个角色（`ID 11..18`）**。你可以直接基于当前词表开展任意角色的适配验证或训练，无需自行修改词表。
* **协作流程**：
  1. 准备认领角色训练或新版本适配前，请先在 **Issues** 留言认领（标明角色名）；
  2. 基于当前 `mod/vocab/` 跑通无头宿主（200 局压测与 0 泄漏自检），或用 `training/scripts/migrate_mod_vocab.py` 从原版 4M 底座无损迁移初始权重；
  3. **仅当上游 STS2 或 Downfall 新增词条时**，才通过 `SpireHost --export-vocab <OUT_DIR> --merge mod/vocab/vocab.json` 严格在末尾追加，并同步更新 `catalog.json`、`removal-ratings.json` 与 `mod/vocab/README.md`；
  4. 任何涉及 `mod/vocab/` 的改动，提交 PR 前必须运行词表自动校验并确认 `errors=0`：
     ```powershell
     python scripts/validate_vocab.py --baseline <prev_vocab.json>
     ```
* **无需修改伴生 Mod 主逻辑**：`SpireAdvisorDownfallMain.cs` 与 `mod/py_hook/sitecustomize.py` 均从 `vocab.json` 动态读取角色 ID 与词表哈希；如需中文文件名别名，可在 `sitecustomize.py` 的 `_EXTRA_ALIASES` 中补充一行。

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
