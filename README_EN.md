# SpireAdvisorDownfall

[中文](README.md) | [English](README_EN.md)

**SpireNet RL training pipeline** and **non-invasive SpireAdvisor companion mod** for **Downfall** characters in *Slay the Spire 2*.

> **Design Principle**: Never modifies `mods/SpireAdvisor/`. `SpireAdvisorDownfall` hooks into `SpireAdvisor` at runtime via Harmony + Python `sitecustomize`, enabling seamless hot-switching across all 6 vanilla characters and supported Downfall characters while staying resilient to upstream `SpireAdvisor` updates.

## What Is This Project?

Built on the [SpireNet](https://github.com/YuuLuo/spirenet) architecture (**bidirectional Transformer encoder + PPO reinforcement learning**), this project losslessly migrates official 4M vanilla checkpoints onto an append-only Downfall vocabulary, trains new characters via headless self-play, and connects the resulting weights directly to the in-game [SpireAdvisor](https://github.com/YuuLuo/spire-advisor) overlay.

Even if you are just curious and do not plan to train models yourself, you can:
* Drop the companion mod and `.pt` checkpoints into your game to watch how an RL agent plays Downfall characters;
* Explore emergent AI playstyle habits learned purely from win/loss self-play (e.g., the 182M-sample Slime Boss checkpoint reaches **60.0%** greedy win rate across 500 A10 games, the 205M-sample Awakened checkpoint reaches **36.0%** on A10, and the 320.8M-sample Hermit `HermitMech` checkpoint reaches **33.8%** on A10 / **91.8%** on A5 across 500 games).

## Model Capability Matrix

*(Evaluated win rates are greedy EMA results without training exploration noise, matching live `SpireAdvisor` behavior.)*

| Character | Character ID | Model Size | Training Samples | Eval Benchmark | Status | Weights |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Hermit** | `HERMIT-HERMIT` | 4M EMA + HermitMech | 320.8M (`v9755`, sweet-spot) | A10 greedy **33.8%** (169/500, 95% CI `[29.8%, 38.1%]`, avg floor 44.2, Act 3 door 78.2%; A5 500g **91.8%**) · [Full Report](docs/reports/hermit/v9755-a10-500g.md) | Usable | [Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases) |
| **Awakened** | `AWAKENED-AWAKENED` | 4M EMA | 205M (`v6230`, sweet-spot) | A10 greedy **36.0%** (180/500, 95% CI `[31.9%, 40.3%]`, avg floor 43.1, Act 3 door 72.4%) · [Full Report](docs/reports/awakened/v6230-a10-500g.md) | Usable | [Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases) |
| **Hexaghost** | `HEXAGHOST-HEXAGHOST` | — | — | — | Open for PR | — |
| **Guardian** | `GUARDIAN-GUARDIAN` | — | — | — | Open for PR | — |
| **Automaton** | `AUTOMATON-AUTOMATON` | — | — | — | Open for PR | — |
| **Champ** | `CHAMP-CHAMP` | — | — | — | Open for PR | — |
| **Snecko** | `SNECKO-SNECKO` | — | — | — | Open for PR | — |
| **Slime Boss** | `SLIMEBOSS-SLIME_BOSS` | 4M EMA | 182M (`v5546`, sweet-spot) | A10 greedy **60.0%** (300/500, 95% CI `[55.6%, 64.2%]`, avg floor 46.1, Act 3 door 88.8%; A8 500g **96.6%**) · [Full Report](docs/reports/slimeboss/v5546-a10-500g.md) | Usable | [Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases) |

> **Hermit `HermitMech` Notes**: `v9755` enables a lightweight `+6,272`-parameter Dead On positioning module; please update the `SpireAdvisorDownfall` companion mod (`py_hook/hermit_mech.py` + `py_hook/sitecustomize.py`) alongside the checkpoint. If a future upstream `SpireAdvisor` release changes internal `SpireNet` APIs, the companion hook automatically disables `HermitMech` and falls back cleanly to `HERMIT-4m-ema-vanilla.pt` in `models/`.
>
> **Awakened Live-Play Notes**: This 4M checkpoint uses zero-feature transfer and does not observe the Spellbook's next spell (`NextSpell`) or the `AwakenMeter` counter; the in-game multi-pile selection popup from **Midden Heap** requires manual player clicks.

### Why Dedicated RL Training? (Zero-Shot Baseline vs. Trained)

Losslessly migrating a vanilla 4M checkpoint onto the Downfall vocabulary without RL fine-tuning (0 samples: keeps vanilla enemy/event/potion/stat knowledge, but has zero learned experience on modded cards and relics) vs. our trained sweet-spot checkpoints on the same 500-game greedy panel (`rng_seed=20261225`):

| Character (Ascension) | Zero-Shot Migrated Baseline (0 samples) | Trained Sweet-Spot | Net Gain |
| :--- | :--- | :--- | :--- |
| **Slime Boss (A8)** | **15.8%** (79/500) · avg floor 28.4 · Act 3 door 24.2% | **96.6%** (483/500) · avg floor 47.5 · Act 3 door 97.8% | **+80.8 pp** (+19.1 floors) |
| **Hermit (A5)** | **3.6%** (18/500) · avg floor 18.6 · Act 3 door 5.2% | **91.8%** (459/500) · avg floor 47.1 · Act 3 door 96.0% | **+88.2 pp** (+28.5 floors) |

## Player Installation

1. Install vanilla **[SpireAdvisor](https://github.com/YuuLuo/spire-advisor)** (v1.9.0+) and the **Downfall** mod (STS2 v0.115.0+).
2. Download `SpireAdvisorDownfall-v*.zip` from **[Releases](https://github.com/liangerrong/SpireAdvisorDownfall/releases)** and extract the `SpireAdvisorDownfall` folder into:
   ```text
   <Slay the Spire 2 Install Dir>\mods\SpireAdvisorDownfall\
   ```
3. Download character `.pt` checkpoints (e.g. `HERMIT-4m-ema.pt`) from **Releases** and place them into:
   ```text
   %LOCALAPPDATA%\SpireAdvisor\models\
   ```
4. Launch the game and pick a supported Downfall character—the advisor will hot-switch models automatically.

> **Note**: Do not install the legacy test mod `SpireAdvisorHermit` alongside `SpireAdvisorDownfall`.

## Repository Layout

```text
SpireAdvisorDownfall/
├── docs/
│   └── reports/              # Per-character evaluation reports & card/relic habit tables
├── mod/                      # Companion mod (C# Harmony + data-driven Python hook)
│   ├── SpireAdvisorDownfallMain.cs
│   ├── py_hook/sitecustomize.py
│   └── vocab/                # Append-only Downfall vocabulary (see mod/vocab/README.md)
├── scripts/
│   ├── build_release.ps1     # Build DLL and stage clean release folder
│   └── validate_vocab.py     # Append-only vocabulary and hash validator
├── training/                 # Headless host patches, vocab migration, eval, and Colab configs
│   ├── patches/spirenet_v0115_downfall.patch
│   ├── host/ModBootstrap.cs
│   ├── scripts/
│   │   ├── migrate_mod_vocab.py
│   │   └── eval_report.py
│   ├── configs/
│   └── notebooks/
├── CONTRIBUTING.md           # Character claim workflow, vocab rules, and PR verification checklist
└── README.md                 # 中文主文档
```

## Building from Source

Requires `.NET 9 SDK` and a local installation of *Slay the Spire 2* + `SpireAdvisor`:

```powershell
.\scripts\build_release.ps1 -Sts2GameDir "C:\Program Files (x86)\Steam\steamapps\common\Slay the Spire 2"
```

## Contributing

Contributions for additional Downfall characters, headless compatibility patches, and stronger checkpoints are welcome!
Please read **[CONTRIBUTING.md](CONTRIBUTING.md)** and **[mod/vocab/README.md](mod/vocab/README.md)** before starting, especially regarding the current vocabulary scope and how to avoid character/card ID collisions across concurrent PRs.

## License

Licensed under the **[MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE)** (`LicenseRef-MITNC-1.0`).

## Acknowledgements & Compliance

* Adapted from [YuuLuo/spirenet](https://github.com/YuuLuo/spirenet) and [YuuLuo/spire-advisor](https://github.com/YuuLuo/spire-advisor) for [lamali292/Downfall](https://github.com/lamali292/Downfall).
* This repository contains **no** copyrighted *Slay the Spire 2* or third-party mod `.dll`/`.pck` binaries or game localization text. Developers extract those locally from their own Steam installation.
