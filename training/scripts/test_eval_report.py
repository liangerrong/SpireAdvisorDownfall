#!/usr/bin/env python3
"""Unit tests for v2 evaluation report generation (adaptive thresholds, Lift synergy, auto-summary)."""
from __future__ import annotations

import unittest
from typing import Any

import eval_report as er


def _make_synthetic_games(n_games: int = 500) -> list[dict[str, Any]]:
    """Build synthetic games exercising staples, true synergy pairs, traps, act shifts, and noise."""
    games: list[dict[str, Any]] = []
    for i in range(n_games):
        win = (i % 2 == 0)  # 50% winrate -> 250 wins
        offers: list[dict[str, Any]] = []

        # High-frequency staple card: offered every game, picked 85%
        offers.append({
            "act": 1,
            "cards": ["STAPLE_CARD", "TRAP_CARD", "WORKHORSE_CARD"],
            "picked": "STAPLE_CARD" if (i % 20 < 17) else ("WORKHORSE_CARD" if i % 20 < 19 else None),
        })
        # Act 1 workhorse vs Act 3 drop
        offers.append({
            "act": 1,
            "cards": ["WORKHORSE_CARD", "SCALER_CARD", "TRAP_CARD"],
            "picked": "WORKHORSE_CARD" if (i % 10 < 8) else None,
        })
        offers.append({
            "act": 3,
            "cards": ["WORKHORSE_CARD", "SCALER_CARD", "TRAP_CARD"],
            "picked": "SCALER_CARD" if (i % 10 < 7) else None,
        })
        # Low-frequency colorless noise card: only offered 8 times out of 500, picked 100%
        if i < 8:
            offers.append({
                "act": 2,
                "cards": ["RARE_NOISE_CARD", "TRAP_CARD"],
                "picked": "RARE_NOISE_CARD",
            })
        # Win-more small-sample card: picked only 6 times (all wins), skipped 100 times
        if i < 106:
            offers.append({
                "act": 2,
                "cards": ["WINMORE_NOISE", "TRAP_CARD"],
                "picked": "WINMORE_NOISE" if (i < 12 and win) else None,
            })

        # Winning Act 3 door decks:
        # - STAPLE_CARD appears in 90% of winning decks (should be excluded from Lift synergy pairs)
        # - SYN_A and SYN_B appear together in 30% of winning decks (high Lift ~3.33)
        # - IND_C appears independently in 40% of winning decks
        deck = ["STRIKE_TEST", "DEFEND_TEST"]
        if win:
            if i % 20 != 0:  # 90% of wins
                deck.append("STAPLE_CARD")
            if i % 10 in (0, 2, 4):  # 30% of wins, always together -> strong synergy!
                deck.extend(["SYN_A", "SYN_B"])
            if i % 4 == 0:
                deck.append("IND_C")
        else:
            if i % 5 == 0:
                deck.append("STAPLE_CARD")

        # Ancient & general relics
        ancient = [
            {"act": 1, "source": "ancient", "offered": ["ANC_GOOD", "ANC_OK"], "picked": "ANC_GOOD" if i % 5 != 0 else "ANC_OK"},
        ]
        if i < 3:
            ancient.append({"act": 1, "source": "ancient", "offered": ["ANC_NOISE", "ANC_OK"], "picked": "ANC_NOISE"})

        relics_held = ["STARTER_RELIC"]
        if i % 4 == 0:
            relics_held.append("COMMON_RELIC")
        if i < 2:
            relics_held.append("ONE_OFF_RELIC")

        games.append({
            "lineup": "TEST-CHAR",
            "ascension": 10,
            "win": win,
            "floor": 51 if win else 48,
            "act": 3,
            "room": "Boss",
            "enemies": ["BIG_BOSS"],
            "act3_door_reached": True,
            "deck_count_at_end": len(deck),
            "act3_door_deck": deck,
            "card_reward_offers": offers,
            "ancient_choices": ancient,
            "relic_choices": ancient,
            "relics_held": relics_held,
            "potions_held_at_end": 0,
            "boss_start_team_hp": [0.85, 0.80, 0.90],
            "counts": {
                "elites_entered_act1": 2,
                "map_choice_elite_vs_other_act1": 3,
                "map_chose_elite_when_alternative_act1": 2,
                "rest:SMITH": 4,
                "rest:HEAL": 2,
                "shop_visits": 3,
                "removal_affordable_with_target": 2,
                "removal_bought": 1,
                "potions_used:Boss": 3,
            },
        })
    return games


class EvalReportV2Tests(unittest.TestCase):
    def test_adaptive_thresholds_scale_with_game_count(self) -> None:
        t100 = er.compute_adaptive_thresholds(n_games=100, n_win_decks=40)
        t500 = er.compute_adaptive_thresholds(n_games=500, n_win_decks=200)
        self.assertLess(t100.min_offered_pick, t500.min_offered_pick)
        self.assertGreaterEqual(t500.min_offered_pick, 40)
        self.assertGreaterEqual(t500.min_picked_lift, 25)
        self.assertGreaterEqual(t500.min_relic_held, 15)
        self.assertLess(t100.min_pair_cooccur, t500.min_pair_cooccur)

    def test_synergy_excludes_staples_and_ranks_by_lift(self) -> None:
        games = _make_synthetic_games(500)
        rarities = {"STAPLE_CARD": "Common", "SYN_A": "Uncommon", "SYN_B": "Uncommon", "IND_C": "Rare"}
        staples, synergies = er.compute_deck_structure(
            games, rarities, min_cooccur=15, max_staple_share=0.75, top_n=10
        )
        # STAPLE_CARD should be top staple
        self.assertTrue(staples)
        self.assertEqual(staples[0].card, "STAPLE_CARD")
        # SYN_A + SYN_B should be top synergy pair with high Lift, and STAPLE_CARD must not appear in synergies
        self.assertTrue(synergies)
        self.assertEqual({synergies[0].card_a, synergies[0].card_b}, {"SYN_A", "SYN_B"})
        self.assertGreater(synergies[0].lift, 1.5)
        for row in synergies:
            self.assertNotIn("STAPLE_CARD", (row.card_a, row.card_b))

    def test_report_filters_noise_and_includes_auto_profile(self) -> None:
        games = _make_synthetic_games(500)
        rarities = {
            "STAPLE_CARD": "Common",
            "TRAP_CARD": "Uncommon",
            "WORKHORSE_CARD": "Common",
            "SCALER_CARD": "Rare",
            "RARE_NOISE_CARD": "Uncommon",
            "WINMORE_NOISE": "Rare",
            "SYN_A": "Uncommon",
            "SYN_B": "Uncommon",
            "IND_C": "Rare",
        }
        relic_rarities = {
            "ANC_GOOD": "Ancient",
            "ANC_OK": "Ancient",
            "ANC_NOISE": "Ancient",
            "STARTER_RELIC": "Starter",
            "COMMON_RELIC": "Common",
            "ONE_OFF_RELIC": "Shop",
        }
        md = er.render_markdown_report(games, card_rarities=rarities, relic_rarities=relic_rarities, lang="zh")

        # Auto profile section must exist
        self.assertIn("AI 打法画像", md)
        # Noise cards/relics must be filtered out under 500-game adaptive thresholds
        self.assertNotIn("RARE_NOISE_CARD", md)
        # WINMORE_NOISE (only 6 picked games) must be excluded from 2b Pick-vs-Skip Lift table
        sec_2b = md.split("### 2b.", 1)[1].split("### 2c.", 1)[0]
        self.assertNotIn("WINMORE_NOISE", sec_2b)
        self.assertNotIn("ANC_NOISE", md)
        self.assertNotIn("ONE_OFF_RELIC", md)
        # Ancient table (section 3) should NOT have noisy WR Lift / Skip WR columns
        sec_3 = md.split("## 3.", 1)[1].split("## 4.", 1)[0]
        self.assertNotIn("跳胜率 | 胜率差", sec_3)
        # Deck structure should split staples and lift synergies
        self.assertIn("6a.", md)
        self.assertIn("6b.", md)
        self.assertIn("SYN_A", md)
        self.assertIn("SYN_B", md)

        # English render must also succeed cleanly
        md_en = er.render_markdown_report(games, card_rarities=rarities, relic_rarities=relic_rarities, lang="en")
        self.assertIn("AI Playstyle Profile", md_en)
        self.assertIn("6b.", md_en)


if __name__ == "__main__":
    unittest.main()
