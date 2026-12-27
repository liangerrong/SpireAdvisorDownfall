"""Unit tests for eval_report.py (Markdown-table evaluation report generator for spire.habit_eval)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import eval_report as er  # noqa: E402


def _make_sample_games() -> list[dict]:
    """Synthetic games.jsonl rows covering wins, losses, per-act offers, Act 3 door decks, and relics."""
    return [
        # Game 0: WIN, Act 3 door reached
        {
            "seed": "SEED00000001",
            "seed_id": 0,
            "lineup": "HERMIT-HERMIT",
            "ascension": 10,
            "result": "win",
            "win": True,
            "floor": 51,
            "deck_count_at_end": [22],
            "act3_door_reached": True,
            "act3_door_deck_size": 21,
            "act3_door_deck": ["DEADEYE", "DEADEYE", "SCALING_FORM", "STRIKE_HERMIT"],
            "card_reward_offers": [
                {"floor": 2, "act": 1, "cards": ["WORKHORSE_A", "DEADEYE", "SCALING_FORM"], "picked": "WORKHORSE_A"},
                {"floor": 4, "act": 1, "cards": ["DEADEYE", "SKIP_ME", "SCALING_FORM"], "picked": "DEADEYE"},
                {"floor": 20, "act": 2, "cards": ["WORKHORSE_A", "SCALING_FORM", "SKIP_ME"], "picked": "SCALING_FORM"},
                {"floor": 38, "act": 3, "cards": ["WORKHORSE_A", "SCALING_FORM", "DEADEYE"], "picked": "SCALING_FORM"},
            ],
            "relic_choices": [
                {"act": 1, "floor": 1, "source": "ancient", "offered": ["NEOW_GIFT_A", "NEOW_GIFT_B", "NEOW_GIFT_C"], "picked": "NEOW_GIFT_A"},
                {"act": 2, "floor": 18, "source": "ancient", "offered": ["PAEL_GIFT_X", "PAEL_GIFT_Y", "PAEL_GIFT_Z"], "picked": "PAEL_GIFT_X"},
                {"act": 3, "floor": 35, "source": "ancient", "offered": ["VAKUU_GIFT_1", "VAKUU_GIFT_2", "VAKUU_GIFT_3"], "picked": "VAKUU_GIFT_1"},
                {"act": 1, "floor": 9, "source": "treasure", "offered": ["VAJRA", "ANCHOR"], "picked": "VAJRA"},
            ],
            "relics_held": ["NEOW_GIFT_A", "PAEL_GIFT_X", "VAKUU_GIFT_1", "VAJRA"],
        },
        # Game 1: WIN, Act 3 door reached
        {
            "seed": "SEED00000002",
            "seed_id": 1,
            "lineup": "HERMIT-HERMIT",
            "ascension": 10,
            "result": "win",
            "win": True,
            "floor": 51,
            "deck_count_at_end": [20],
            "act3_door_reached": True,
            "act3_door_deck_size": 20,
            "act3_door_deck": ["DEADEYE", "SCALING_FORM", "STRIKE_HERMIT"],
            "card_reward_offers": [
                {"floor": 2, "act": 1, "cards": ["WORKHORSE_A", "DEADEYE", "SCALING_FORM"], "picked": "DEADEYE"},
                {"floor": 5, "act": 1, "cards": ["WORKHORSE_A", "SKIP_ME", "SCALING_FORM"], "picked": "WORKHORSE_A"},
                {"floor": 39, "act": 3, "cards": ["WORKHORSE_A", "SCALING_FORM", "SKIP_ME"], "picked": "SCALING_FORM"},
            ],
            "relic_choices": [
                {"act": 1, "floor": 1, "source": "ancient", "offered": ["NEOW_GIFT_A", "NEOW_GIFT_B", "NEOW_GIFT_C"], "picked": "NEOW_GIFT_A"},
                {"act": 2, "floor": 18, "source": "ancient", "offered": ["PAEL_GIFT_X", "PAEL_GIFT_Y", "PAEL_GIFT_Z"], "picked": "PAEL_GIFT_Y"},
                {"act": 3, "floor": 35, "source": "ancient", "offered": ["VAKUU_GIFT_1", "VAKUU_GIFT_2", "VAKUU_GIFT_3"], "picked": "VAKUU_GIFT_1"},
                {"act": 2, "floor": 25, "source": "shop", "offered": ["VAJRA", "LANTERN"], "picked": "VAJRA"},
            ],
            "relics_held": ["NEOW_GIFT_A", "PAEL_GIFT_Y", "VAKUU_GIFT_1", "VAJRA"],
        },
        # Game 2: LOSS in Act 3
        {
            "seed": "SEED00000003",
            "seed_id": 2,
            "lineup": "HERMIT-HERMIT",
            "ascension": 10,
            "result": "loss",
            "win": False,
            "floor": 42,
            "deck_count_at_end": [26],
            "act3_door_reached": False,
            "act3_door_deck_size": None,
            "act3_door_deck": None,
            "card_reward_offers": [
                {"floor": 3, "act": 1, "cards": ["WORKHORSE_A", "DEADEYE", "SCALING_FORM"], "picked": "WORKHORSE_A"},
                {"floor": 40, "act": 3, "cards": ["WORKHORSE_A", "SCALING_FORM", "SKIP_ME"], "picked": "SCALING_FORM"},
            ],
            "relic_choices": [
                {"act": 1, "floor": 1, "source": "ancient", "offered": ["NEOW_GIFT_A", "NEOW_GIFT_B", "NEOW_GIFT_C"], "picked": "NEOW_GIFT_B"},
                {"act": 2, "floor": 18, "source": "ancient", "offered": ["PAEL_GIFT_X", "PAEL_GIFT_Y", "PAEL_GIFT_Z"], "picked": "PAEL_GIFT_Y"},
            ],
            "relics_held": ["NEOW_GIFT_B", "PAEL_GIFT_Y", "LANTERN"],
        },
        # Game 3: LOSS in Act 2
        {
            "seed": "SEED00000004",
            "seed_id": 3,
            "lineup": "HERMIT-HERMIT",
            "ascension": 10,
            "result": "loss",
            "win": False,
            "floor": 24,
            "deck_count_at_end": [18],
            "act3_door_reached": False,
            "act3_door_deck_size": None,
            "act3_door_deck": None,
            "card_reward_offers": [
                {"floor": 2, "act": 1, "cards": ["DEADEYE", "SKIP_ME", "WORKHORSE_A"], "picked": None},
                {"floor": 20, "act": 2, "cards": ["DEADEYE", "SKIP_ME", "SCALING_FORM"], "picked": "SKIP_ME"},
            ],
            "relic_choices": [
                {"act": 1, "floor": 1, "source": "ancient", "offered": ["NEOW_GIFT_A", "NEOW_GIFT_B", "NEOW_GIFT_C"], "picked": "NEOW_GIFT_B"},
            ],
            "relics_held": ["NEOW_GIFT_B"],
        },
    ]


def _make_sample_rarities() -> tuple[dict[str, str], dict[str, str]]:
    card_rarities = {
        "DEADEYE": "Uncommon",
        "WORKHORSE_A": "Common",
        "SCALING_FORM": "Rare",
        "SKIP_ME": "Common",
    }
    relic_rarities = {
        "NEOW_GIFT_A": "Ancient",
        "NEOW_GIFT_B": "Ancient",
        "NEOW_GIFT_C": "Ancient",
        "PAEL_GIFT_X": "Ancient",
        "PAEL_GIFT_Y": "Ancient",
        "PAEL_GIFT_Z": "Ancient",
        "VAKUU_GIFT_1": "Ancient",
        "VAKUU_GIFT_2": "Ancient",
        "VAKUU_GIFT_3": "Ancient",
        "VAJRA": "Common",
        "ANCHOR": "Common",
        "LANTERN": "Common",
    }
    return card_rarities, relic_rarities


class TestEvalReport(unittest.TestCase):
    def test_overview_stats(self) -> None:
        games = _make_sample_games()
        rows = er.compute_overview(games)
        self.assertEqual(len(rows), 1)
        ov = rows[0]
        self.assertEqual(ov.character, "HERMIT-HERMIT")
        self.assertEqual(ov.ascension, 10)
        self.assertEqual(ov.games, 4)
        self.assertEqual(ov.wins, 2)
        self.assertAlmostEqual(ov.winrate, 0.5)
        self.assertAlmostEqual(ov.mean_floor, (51 + 51 + 42 + 24) / 4.0)
        self.assertEqual(ov.max_floor, 51)
        self.assertAlmostEqual(ov.mean_deck_size, (22 + 20 + 26 + 18) / 4.0)
        self.assertEqual(ov.act3_door_count, 2)

    def test_pick_vs_skip_lift(self) -> None:
        games = _make_sample_games()
        card_r, _ = _make_sample_rarities()
        lift_rows = er.compute_card_lift(games, card_r, min_picked=1, min_skipped=1)
        by_card = {r.card: r for r in lift_rows}
        # DEADEYE: picked in Game 0 (win), Game 1 (win) -> 2/2 = 100%; skipped in Game 2 (loss), Game 3 (loss) -> 0/2 = 0%
        self.assertIn("DEADEYE", by_card)
        de = by_card["DEADEYE"]
        self.assertEqual(de.rarity, "Uncommon")
        self.assertEqual(de.picked_games, 2)
        self.assertEqual(de.skipped_games, 2)
        self.assertAlmostEqual(de.pick_wr, 1.0)
        self.assertAlmostEqual(de.skip_wr, 0.0)
        self.assertAlmostEqual(de.lift_pp, 100.0)

        # Threshold filtering
        filtered = er.compute_card_lift(games, card_r, min_picked=3, min_skipped=1)
        self.assertNotIn("DEADEYE", {r.card for r in filtered})

    def test_highest_pick_rate_and_held_rate(self) -> None:
        games = _make_sample_games()
        card_r, _ = _make_sample_rarities()
        pick_rows, held_label = er.compute_card_pick_rates(games, card_r, min_offered=2)
        self.assertEqual(held_label, "Act 3 Door %")
        by_card = {r.card: r for r in pick_rows}
        # SCALING_FORM offered 10 times (G0: 4, G1: 3, G2: 2, G3: 1), picked 4 times (G0: 2, G1: 1, G2: 1)
        sf = by_card["SCALING_FORM"]
        self.assertEqual(sf.picked, 4)
        self.assertEqual(sf.offered, 10)
        self.assertAlmostEqual(sf.pick_rate, 4 / 10)
        # Held in both Act 3 door decks (G0 and G1) -> 2/2 = 100%
        self.assertAlmostEqual(sf.held_rate, 1.0)

    def test_act1_workhorse_and_late_scaling(self) -> None:
        games = _make_sample_games()
        card_r, _ = _make_sample_rarities()
        workhorses, scalers = er.compute_act_shift_cards(games, card_r, min_act_offered=2)
        # WORKHORSE_A: Act 1 picked 3/5 = 60%, Act 3 picked 0/3 = 0% -> delta = -60 pp
        self.assertTrue(len(workhorses) >= 1)
        wh = workhorses[0]
        self.assertEqual(wh.card, "WORKHORSE_A")
        self.assertAlmostEqual(wh.act1_rate, 3 / 5)
        self.assertAlmostEqual(wh.act3_rate, 0.0)
        self.assertAlmostEqual(wh.delta_pp, -60.0)

        # SCALING_FORM: Act 1 picked 0/5 = 0%, Act 3 picked 3/3 = 100% -> delta = +100 pp
        self.assertTrue(len(scalers) >= 1)
        sc = scalers[0]
        self.assertEqual(sc.card, "SCALING_FORM")
        self.assertAlmostEqual(sc.act1_rate, 0.0)
        self.assertAlmostEqual(sc.act3_rate, 1.0)
        self.assertAlmostEqual(sc.delta_pp, 100.0)

    def test_relic_and_ancient_tables_when_present(self) -> None:
        games = _make_sample_games()
        _, relic_r = _make_sample_rarities()
        act_tables = er.compute_ancient_choices_by_act(games, relic_r)
        self.assertIn(1, act_tables)
        self.assertIn(2, act_tables)
        self.assertIn(3, act_tables)
        a1 = {r.relic: r for r in act_tables[1]}
        # NEOW_GIFT_A picked 2/4 (G0 win, G1 win), skipped in G2 loss, G3 loss -> +100 pp lift
        self.assertEqual(a1["NEOW_GIFT_A"].picked, 2)
        self.assertEqual(a1["NEOW_GIFT_A"].offered, 4)
        self.assertAlmostEqual(a1["NEOW_GIFT_A"].lift_pp, 100.0)

        gen_relics = er.compute_general_relics(games, relic_r, min_offered=1)
        by_r = {r.relic: r for r in gen_relics}
        self.assertIn("VAJRA", by_r)
        self.assertEqual(by_r["VAJRA"].picked, 2)
        self.assertEqual(by_r["VAJRA"].offered, 2)
        self.assertEqual(by_r["VAJRA"].held_games, 2)
        self.assertAlmostEqual(by_r["VAJRA"].held_wr, 1.0)

    def test_no_double_counting_when_both_ancient_and_relic_choices_present(self) -> None:
        games = _make_sample_games()
        for g in games:
            g["ancient_choices"] = [c for c in g["relic_choices"] if c["source"] == "ancient"]
        _, relic_r = _make_sample_rarities()
        act_tables = er.compute_ancient_choices_by_act(games, relic_r)
        a1 = {r.relic: r for r in act_tables[1]}
        self.assertEqual(a1["NEOW_GIFT_A"].picked, 2)
        self.assertEqual(a1["NEOW_GIFT_A"].offered, 4)
        gen_relics = er.compute_general_relics(games, relic_r, min_offered=1)
        by_r = {r.relic: r for r in gen_relics}
        self.assertEqual(by_r["NEOW_GIFT_A"].offered, 4)

    def test_stock_habit_eval_without_relic_fields_renders_clean_markdown(self) -> None:
        games = _make_sample_games()
        for g in games:
            g.pop("relic_choices", None)
            g.pop("relics_held", None)
        card_r, relic_r = _make_sample_rarities()
        md_en = er.render_markdown_report(
            games,
            card_rarities=card_r,
            relic_rarities=relic_r,
            min_picked=1,
            min_skipped=1,
            min_offered=1,
            min_act_offered=2,
            lang="en",
        )
        # Must be plain Markdown tables, no HTML dashboard chrome
        self.assertNotIn("<div", md_en)
        self.assertNotIn("<style", md_en)
        self.assertIn("| Character |", md_en)
        self.assertIn("Pick-vs-Skip Winrate Lift", md_en)
        self.assertIn("Highest Pick Rate", md_en)
        self.assertIn("Act 1 Workhorse", md_en)
        self.assertIn("Late-Game Scaling", md_en)
        self.assertIn("Relic & Ancient", md_en)
        self.assertIn("relic_choices", md_en)

    def test_zh_names_and_chinese_headers_rendering(self) -> None:
        games = _make_sample_games()
        card_r, relic_r = _make_sample_rarities()
        zh_names = {
            "character": {"HERMIT-HERMIT": "亡命之徒"},
            "card": {
                "DEADEYE": "神枪手",
                "WORKHORSE_A": "打工牌甲",
                "SCALING_FORM": "终局形态",
            },
            "relic": {
                "NEOW_GIFT_A": "涅奥赠礼甲",
                "VAJRA": "金刚杵",
            },
        }
        md_zh = er.render_markdown_report(
            games,
            card_rarities=card_r,
            relic_rarities=relic_r,
            zh_names=zh_names,
            lang="zh",
            min_picked=1,
            min_skipped=1,
            min_offered=1,
            min_act_offered=2,
        )
        self.assertNotIn("<div", md_zh)
        self.assertNotIn("<style", md_zh)
        # Chinese headers
        self.assertIn("| 角色 |", md_zh)
        self.assertIn("| 卡牌 | 稀有度 | 选胜率 | 跳胜率 | 胜率差 |", md_zh)
        self.assertIn("三幕门持有率", md_zh)
        self.assertIn("第1幕古神赠礼", md_zh)
        self.assertIn("第2幕古神赠礼", md_zh)
        self.assertIn("第3幕古神赠礼", md_zh)
        # Chinese names + fallback to raw ID when missing
        self.assertIn("亡命之徒", md_zh)
        self.assertIn("神枪手", md_zh)
        self.assertIn("打工牌甲", md_zh)
        self.assertIn("终局形态", md_zh)
        self.assertIn("SKIP_ME", md_zh)
        self.assertIn("涅奥赠礼甲", md_zh)
        self.assertIn("金刚杵", md_zh)
        # Chinese rarities
        self.assertIn("| 罕见 |", md_zh)
        self.assertIn("| 普通 |", md_zh)
        self.assertIn("| 稀有 |", md_zh)
        self.assertIn("| 古物 |", md_zh)

    def test_load_zh_names_helper_and_cli_flags(self) -> None:
        self.assertEqual(er.load_zh_names(None), {})
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            self.assertEqual(er.load_zh_names(p / "missing.json"), {})
            zh_file = p / "zh_names.json"
            zh_file.write_text(
                json.dumps({"card": {"deadeye": "神枪手"}, "relic": {"vajra": "金刚杵"}, "character": {"hermit-hermit": "亡命之徒"}}),
                encoding="utf-8",
            )
            loaded = er.load_zh_names(zh_file)
            self.assertEqual(loaded["card"]["DEADEYE"], "神枪手")
            self.assertEqual(loaded["relic"]["VAJRA"], "金刚杵")
            self.assertEqual(loaded["character"]["HERMIT-HERMIT"], "亡命之徒")

            games_p = p / "games.jsonl"
            games_p.write_text("\n".join(json.dumps(g) for g in _make_sample_games()) + "\n", encoding="utf-8")
            out_p = p / "report.md"
            rc = er.main([
                "--games", str(games_p),
                "--zh-names", str(zh_file),
                "--lang", "zh",
                "--min-picked", "1",
                "--min-skipped", "1",
                "--min-offered", "1",
                "--min-act-offered", "2",
                "--out", str(out_p),
            ])
            self.assertEqual(rc, 0)
            content = out_p.read_text(encoding="utf-8")
            self.assertIn("神枪手", content)
            self.assertIn("金刚杵", content)
            self.assertIn("| 卡牌 |", content)

    def test_load_rarities_from_vocab_and_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            vocab = {
                "categories": {
                    "card": {"entries": ["<PAD>", "<UNK>", "DEADEYE", "WORKHORSE_A"], "retired": []},
                    "relic": {"entries": ["<PAD>", "<UNK>", "VAJRA"], "retired": []},
                }
            }
            catalog = {
                "categories": {
                    "card": {
                        "2": [{"rarity": "Uncommon", "type": "Attack"}],
                        "3": [{"rarity": "Common", "type": "Skill"}],
                    },
                    "relic": {
                        "2": {"rarity": "Common"},
                    },
                }
            }
            (p / "vocab.json").write_text(json.dumps(vocab), encoding="utf-8")
            (p / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
            cr, rr = er.load_rarities(p / "vocab.json", p / "catalog.json")
            self.assertEqual(cr["DEADEYE"], "Uncommon")
            self.assertEqual(cr["WORKHORSE_A"], "Common")
            self.assertEqual(rr["VAJRA"], "Common")

    def test_build_habit_eval_cmd_enforces_gamelog_games_zero(self) -> None:
        cmd = er.build_habit_eval_command(
            python_exe=sys.executable,
            checkpoint=Path("ckpt.pt"),
            host_config=Path("windows.toml"),
            panel=Path("panel.json"),
            out_dir=Path("out_dir"),
            habit="baseline",
            commit_select="on",
            removal_rule="off",
            envs=4,
            device="cpu",
            weights="ema",
            no_graphs=True,
        )
        idx = cmd.index("--gamelog-games")
        self.assertEqual(cmd[idx + 1], "0")
        self.assertIn("spire.habit_eval", cmd)
        self.assertIn("--no-graphs", cmd)

    def test_general_relics_sorted_by_held_games_not_raw_winrate(self) -> None:
        games = [
            {"win": True, "relics_held": ["COMMON_A", "RARE_LUCKY"]},
            {"win": True, "relics_held": ["COMMON_A"]},
            {"win": False, "relics_held": ["COMMON_A"]},
            {"win": False, "relics_held": []},
        ]
        rows = er.compute_general_relics(games, {"COMMON_A": "Common", "RARE_LUCKY": "Rare"}, min_offered=1, top_n=10)
        # COMMON_A held 3 times (66.7% WR) must rank above RARE_LUCKY held 1 time (100% WR)
        self.assertEqual(rows[0].relic, "COMMON_A")
        self.assertEqual(rows[0].held_games, 3)
        self.assertAlmostEqual(rows[0].lift_vs_base_pp, (2 / 3 - 0.5) * 100.0)
        self.assertEqual(rows[1].relic, "RARE_LUCKY")

    def test_lowest_pick_cards_loss_causes_discipline_and_archetypes(self) -> None:
        games = _make_sample_games()
        # Enrich loss rows with act/room/enemies and counts/boss_start_team_hp/potions
        games[0]["counts"] = {"elites_entered_act1": 2, "map_choice_elite_vs_other_act1": 3, "map_chose_elite_when_alternative_act1": 2, "rest:SMITH": 3, "rest:HEAL": 1, "shop_visits": 2, "removal_affordable_with_target": 2, "removal_bought": 1, "potions_used:Boss": 2}
        games[0]["boss_start_team_hp"] = [0.85, 0.75, 0.90]
        games[0]["potions_held_at_end"] = 1
        games[2]["act"] = 3
        games[2]["room"] = "Boss"
        games[2]["enemies"] = ["TIME_EATER"]
        games[3]["act"] = 2
        games[3]["room"] = "Elite"
        games[3]["enemies"] = ["SLAVERS"]

        card_r, relic_r = _make_sample_rarities()
        traps = er.compute_lowest_pick_cards(games, card_r, min_offered=2, top_n=5)
        self.assertTrue(len(traps) >= 1)
        self.assertEqual(traps[0].card, "SKIP_ME")

        loss_sum = er.compute_loss_causes(games, top_n=5)
        self.assertIsNotNone(loss_sum)
        assert loss_sum is not None
        self.assertEqual(loss_sum.total_losses, 2)
        self.assertEqual({k.encounter for k in loss_sum.killers}, {"TIME_EATER", "SLAVERS"})

        disc = er.compute_playstyle_discipline(games, lang="zh")
        cats = {r.category for r in disc}
        self.assertIn("路线 / 精英", cats)
        self.assertIn("篝火策略", cats)
        self.assertIn("商店 / 删牌", cats)
        self.assertIn("药水纪律", cats)
        self.assertIn("血线控制", cats)

        pairs = er.compute_deck_archetypes(games, card_r, min_cooccur=2, top_n=5)
        self.assertEqual(len(pairs), 1)
        self.assertEqual((pairs[0].card_a, pairs[0].card_b), ("DEADEYE", "SCALING_FORM"))
        self.assertEqual(pairs[0].cooccur_games, 2)

        md = er.render_markdown_report(
            games,
            card_rarities=card_r,
            relic_rarities=relic_r,
            lang="zh",
            min_picked=1,
            min_skipped=1,
            min_offered=2,
            min_act_offered=2,
        )
        self.assertIn("### 2e. 最低选取率", md)
        self.assertIn("### 3d. 通用遗物", md)
        self.assertIn("vs 基准", md)
        self.assertIn("## 4. 败局死因解剖", md)
        self.assertIn("## 5. 路线、篝火、商店与药水纪律", md)
        self.assertIn("## 6. 核心牌共现骨架", md)


if __name__ == "__main__":
    unittest.main()
