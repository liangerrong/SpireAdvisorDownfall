# SpireAdvisorDownfall

为《杀戮尖塔 2》（Slay the Spire 2）的 **Downfall** Mod 角色提供 **SpireNet RL 训练管线** 与 **SpireAdvisor 零入侵伴生 Mod**。

> **设计原则**：完全不修改 `mods/SpireAdvisor/` 本体，通过独立伴生 Mod `SpireAdvisorDownfall` 在运行时自动挂钩，兼容原版 6 角色与 Downfall 角色无缝热切换，且不受 `SpireAdvisor` 上游更新影响。

## 当前支持角色

| 角色 | 角色 ID | 模型规模 | 状态 | 权重下载 |
| :--- | :--- | :--- | :--- | :--- |
| **隐士（Hermit）** | `HERMIT-HERMIT` | 4M EMA | 训练与验证中 | [GitHub Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases) |
| 觉醒者（Awakened） | `AWAKENED-AWAKENED` | — | 欢迎 PR | — |
| 其他 Downfall 角色 | — | — | 欢迎 PR | — |

## 玩家安装指南

1. 确保已安装原版 **[SpireAdvisor](https://github.com/YuuLuo/spire-advisor)**（v1.9.0+）与 **Downfall** Mod（STS2 v0.115.0+）。
2. 从本仓库 **Releases** 下载 `SpireAdvisorDownfall.zip`，解压至：
   ```text
   <Slay the Spire 2 安装目录>\mods\SpireAdvisorDownfall\
   ```
3. 从 **Releases** 下载对应角色的 `.pt` 权重（如 `HERMIT-4m-ema.pt`），放入：
   ```text
   %LOCALAPPDATA%\SpireAdvisor\models\
   ```
4. 正常启动游戏，选择 Downfall 角色即可自动切换模型并显示实时胜率与出牌建议。

> **注意**：请勿同时安装旧版测试用 `SpireAdvisorHermit` 与 `SpireAdvisorDownfall`。

## 仓库结构

```text
SpireAdvisorDownfall/
├── mod/                      # SpireAdvisorDownfall 伴生 Mod（C# Harmony + 数据驱动 Python Hook）
│   ├── SpireAdvisorDownfallMain.cs
│   ├── py_hook/sitecustomize.py
│   └── vocab/                # 追加式 Downfall 词表（不含游戏本体版权文本）
├── scripts/
│   └── build_release.ps1     # 一键编译并打包发布目录
├── training/                 # 面向贡献者的无头宿主补丁、词表迁移与 Colab 训练配置
│   ├── patches/spirenet_v0115_downfall.patch
│   ├── host/ModBootstrap.cs
│   ├── scripts/migrate_mod_vocab.py
│   ├── configs/
│   └── notebooks/
└── CONTRIBUTING.md           # 新增 Downfall 角色的词表规范与 PR 验收标准
```

## 从源码编译伴生 Mod

需要 `.NET 9 SDK` 以及本地已安装的《杀戮尖塔 2》与 `SpireAdvisor`：

```powershell
.\scripts\build_release.ps1 -Sts2GameDir "C:\Program Files (x86)\Steam\steamapps\common\Slay the Spire 2"
```

## 许可协议

本项目采用 **[MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE)**（`LicenseRef-MITNC-1.0`）。

## 致谢与合规声明

* 本项目基于 [YuuLuo/spirenet](https://github.com/YuuLuo/spirenet) 与 [YuuLuo/spire-advisor](https://github.com/YuuLuo/spire-advisor) 进行适配，适配目标 Mod 为 [lamali292/Downfall](https://github.com/lamali292/Downfall)。
* 本仓库**不包含**任何《杀戮尖塔 2》本体或第三方 Mod 的 `.dll`、`.pck` 及游戏版权本地化文本；所有游戏二进制需由开发者从自己合法拥有的 Steam 客户端本地准备。
