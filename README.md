# SpireAdvisorDownfall

[中文](README.md) | [English](README_EN.md)

为《杀戮尖塔 2》（Slay the Spire 2）的 **Downfall** Mod 角色提供 **SpireNet 强化学习训练管线** 与 **SpireAdvisor 零入侵伴生 Mod**。

> **设计原则**：完全不修改原版 `mods/SpireAdvisor/` 本体。通过独立伴生 Mod `SpireAdvisorDownfall` 在运行时自动挂钩，实现原版 6 角色与 Downfall 角色的无缝热切换，且不受 `SpireAdvisor` 上游版本更新影响。

## 这个项目在做什么？

本项目基于 [SpireNet](https://github.com/YuuLuo/spirenet) 架构（**双向注意力 Transformer + PPO 强化学习**），通过从原版 4M 底座做**无损词表扩展迁移**，让 AI 在无头环境中进行数千万步自我博弈，学会打 Downfall 的全新角色，并直接接入游戏内 [SpireAdvisor](https://github.com/YuuLuo/spire-advisor) 显示实时胜率与出牌建议。

哪怕你不打算自己训练模型，也可以直接：
* 下载 Release 里的伴生 Mod 与 `.pt` 权重，在游戏里看看 AI 会怎么打 Downfall 角色；
* 观察 AI 在完全没有人类规则干预下自己摸索出的选牌偏好、路线纪律与卡组厚度（例如 182M 样本的史莱姆老大 AI 在 A10 500 局贪心评测已达 **60.0%** 胜率，205M 样本的觉醒者 AI 达 **36.0%**，320.8M 样本的隐士 `HermitMech` AI 达 **33.8%**、A5 达 **91.8%**）。

## 模型能力一览（多角色矩阵）

*(注：评估胜率为关闭随机探索后的贪心 EMA 实战结果，与游戏内 `SpireAdvisor` 实际表现一致。)*

| 角色 | 角色 ID | 模型规模 | 训练样本量 | 评估基准胜率 | 当前状态 | 权重下载 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **隐士（Hermit）** | `HERMIT-HERMIT` | 4M EMA + HermitMech | 320.8M（`v9755`，甜点版） | A10 贪心 **33.8%**（169/500，95% CI `[29.8%, 38.1%]`，均层 44.2，三幕门 78.2%；A5 500 局 **91.8%**）· [详细报告](docs/reports/hermit/v9755-a10-500g.md) | 可用 | [Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases) |
| **觉醒者（Awakened）** | `AWAKENED-AWAKENED` | 4M EMA | 205M（`v6230`，甜点版） | A10 贪心 **36.0%**（180/500，95% CI `[31.9%, 40.3%]`，均层 43.1，三幕门 72.4%）· [详细报告](docs/reports/awakened/v6230-a10-500g.md) | 可用 | [Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases) |
| **六火亡魂（Hexaghost）** | `HEXAGHOST-HEXAGHOST` | — | — | — | 待认领 / 欢迎 PR | — |
| **守护者（Guardian）** | `GUARDIAN-GUARDIAN` | — | — | — | 待认领 / 欢迎 PR | — |
| **铜制机械人（Automaton）** | `AUTOMATON-AUTOMATON` | — | — | — | 待认领 / 欢迎 PR | — |
| **第一勇士（Champ）** | `CHAMP-CHAMP` | — | — | — | 待认领 / 欢迎 PR | — |
| **异蛇（Snecko）** | `SNECKO-SNECKO` | — | — | — | 待认领 / 欢迎 PR | — |
| **史莱姆老大（Slime Boss）** | `SLIMEBOSS-SLIME_BOSS` | 4M EMA | 182M（`v5546`，甜点版） | A10 贪心 **60.0%**（300/500，95% CI `[55.6%, 64.2%]`，均层 46.1，三幕门 88.8%；A8 500 局 **96.6%**）· [详细报告](docs/reports/slimeboss/v5546-a10-500g.md) | 可用 | [Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases) |

> **隐士 `HermitMech` 说明**：`v9755` 权重启用了仅 `+6,272` 参数的轻量隐士专属 Dead On 位置模块，升级时请同步更新伴生 Mod `SpireAdvisorDownfall`（包含 `py_hook/hermit_mech.py` 与 `py_hook/sitecustomize.py`）。若未来上游 `SpireAdvisor` 大版本变更内部接口，伴生 Mod 会自动禁用热补丁并无缝回退至同目录的原版隐士备份权重（`HERMIT-4m-ema-vanilla.pt`）。
>
> **觉醒者实战说明**：当前 4M 权重采用零新增特征迁移，不观测法术书下一张法术（`NextSpell`）与觉醒进度槽（`AwakenMeter`）；游戏内「废料堆（Midden Heap）」多牌堆选择弹窗需玩家手动点选。

### 为什么需要专属 RL 训练？（零样本迁移盲测 vs 训练后）

只把原版 4M 权重无损迁移到 Downfall 词表而不做强化学习训练（0 样本，保留原版对通用敌人、事件、药水与数值的认知，但缺乏新角色专属牌/遗物实战经验），在相同随机种子（`20261225`）与 500 局贪心评测下的对比如下：

| 角色（进阶） | 零样本迁移盲测（0 样本） | 专属 RL 甜点权重 | 净提升 |
| :--- | :--- | :--- | :--- |
| **史莱姆老大（A8）** | 胜率 **15.8%**（79/500）· 均层 28.4 · 三幕门 24.2% | 胜率 **96.6%**（483/500）· 均层 47.5 · 三幕门 97.8% | **+80.8 pp**（均层 +19.1） |
| **隐士（A5）** | 胜率 **3.6%**（18/500）· 均层 18.6 · 三幕门 5.2% | 胜率 **91.8%**（459/500）· 均层 47.1 · 三幕门 96.0% | **+88.2 pp**（均层 +28.5） |

## 玩家安装指南

1. 确保已安装原版 **[SpireAdvisor](https://github.com/YuuLuo/spire-advisor)**（v1.9.0+）与 **Downfall** Mod（STS2 v0.115.0+）。
2. 从本仓库 **[Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases)** 下载 `SpireAdvisorDownfall-v*.zip`，解压后将 `SpireAdvisorDownfall` 文件夹放入：
   ```text
   <Slay the Spire 2 安装目录>\mods\SpireAdvisorDownfall\
   ```
3. 从 **Releases** 下载对应角色的 `.pt` 权重（如 `HERMIT-4m-ema.pt`），放入：
   ```text
   %LOCALAPPDATA%\SpireAdvisor\models\
   ```
4. 正常启动游戏，选择已支持的 Downfall 角色即可自动热切换模型并显示实时建议。

> **注意**：请勿同时安装旧版测试用 `SpireAdvisorHermit` 与 `SpireAdvisorDownfall`。

## 仓库结构

```text
SpireAdvisorDownfall/
├── docs/
│   └── reports/              # 各角色详细评测报告与 AI 选牌/遗物统计表
├── mod/                      # SpireAdvisorDownfall 伴生 Mod（C# Harmony + 数据驱动 Python Hook）
│   ├── SpireAdvisorDownfallMain.cs
│   ├── py_hook/sitecustomize.py
│   └── vocab/                # 追加式 Downfall 词表（详见 mod/vocab/README.md）
├── scripts/
│   ├── build_release.ps1     # 一键编译并打包发布目录
│   └── validate_vocab.py     # 词表追加式规范与哈希校验
├── training/                 # 面向贡献者的无头宿主补丁、词表迁移、评测与 Colab 训练配置
│   ├── patches/spirenet_v0115_downfall.patch
│   ├── host/ModBootstrap.cs
│   ├── scripts/
│   │   ├── migrate_mod_vocab.py
│   │   └── eval_report.py
│   ├── configs/
│   └── notebooks/
├── CONTRIBUTING.md           # 新增角色认领流程、词表规范与 PR 验收标准
└── README_EN.md              # English README
```

## 从源码编译伴生 Mod

需要 `.NET 9 SDK` 以及本地已安装的《杀戮尖塔 2》与 `SpireAdvisor`：

```powershell
.\scripts\build_release.ps1 -Sts2GameDir "C:\Program Files (x86)\Steam\steamapps\common\Slay the Spire 2"
```

## 参与贡献

欢迎认领未完成的 Downfall 角色、提交无头兼容补丁或分享更强权重！
请先阅读 **[CONTRIBUTING.md](CONTRIBUTING.md)** 与 **[mod/vocab/README.md](mod/vocab/README.md)**，了解当前词表范围、如何避免多人新增角色 ID 冲突以及 PR 验收标准。

## 许可协议

本项目采用 **[MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE)**（`LicenseRef-MITNC-1.0`）。

## 致谢与合规声明

* 本项目基于 [YuuLuo/spirenet](https://github.com/YuuLuo/spirenet) 与 [YuuLuo/spire-advisor](https://github.com/YuuLuo/spire-advisor) 适配，目标 Mod 为 [lamali292/Downfall](https://github.com/lamali292/Downfall)。
* 本仓库**不包含**任何《杀戮尖塔 2》本体或第三方 Mod 的 `.dll`、`.pck` 及游戏版权本地化文本；所有游戏二进制需由开发者从合法拥有的 Steam 客户端本地准备。
