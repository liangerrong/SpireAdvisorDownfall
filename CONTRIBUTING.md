# 贡献指南（新增 Downfall 角色 PR 规范）

欢迎提交新 Downfall 角色的无头适配、训练配置与权重！为了保证多角色在同一词表下长期兼容且避免多人并发 PR 导致 ID 撞车，提交 PR 前请遵循以下流程。

## 1. 先开 Issue 认领，避免词表 ID 冲突

* 请先查看 **[mod/vocab/README.md](mod/vocab/README.md)** 了解当前 `mod/vocab/vocab.json` 已收录的角色范围。
* **当前现状**：仓库里的 `mod/vocab/vocab.json` 目前只收录了 **原版 STS2 + 隐士（`ID 11`）**，尚未合并全部 Downfall 角色。
* **协作流程**：
  1. 准备适配新角色前，请先在 **Issues** 留言认领（标明角色名）；
  2. 你可以先在本地分支跑通该角色的无头宿主（`ModBootstrap.cs` 补丁、200 局压测、0 泄漏自检）；
  3. **正式投入大算力训练前**，请先提草稿 PR 或与维护者对齐词表：由维护者按严格追加规则把新角色（或全量 Downfall 角色）合并进统一的 `mod/vocab/vocab.json`，确保所有历史 ID（`0..10` 原版 + `11` 隐士）前缀完全不变。
  4. 已在旧版前缀词表上训练好的权重，可通过 `training/scripts/migrate_mod_vocab.py` 无损迁移到扩展后的统一词表。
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
