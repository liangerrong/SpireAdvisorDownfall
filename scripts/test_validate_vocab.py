"""Unit tests for SpireAdvisorDownfall/scripts/validate_vocab.py."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import validate_vocab  # noqa: E402


def _make_vocab(
    *,
    extra_cards: list[str] | None = None,
    extra_characters: list[str] | None = None,
    game_version: str = "v0.115.0",
    retired_cards: list[str] | None = None,
) -> dict:
    cards = [
        "<PAD>",
        "<UNK>",
        "STRIKE_IRONCLAD",
        "DEFEND_IRONCLAD",
        "ASCENDERS_BANE",
        "BURN",
    ] + list(extra_cards or [])
    characters = [
        "<PAD>",
        "<UNK>",
        "DEFECT",
        "DEPRECATED_CHARACTER",
        "FOOL",
        "IRONCLAD",
        "NECROBINDER",
        "RANDOM_CHARACTER",
        "REGENT",
        "ROTATING_CHARACTER",
        "SILENT",
    ] + list(extra_characters or [])
    return {
        "schema": 1,
        "vocab_version": 5,
        "game_version": game_version,
        "categories": {
            "card": {
                "entries": cards,
                "retired": list(retired_cards or []),
            },
            "character": {
                "entries": characters,
                "retired": [],
            },
        },
    }


def _make_catalog(vocab: dict, *, card_types: dict[str, str] | None = None, vocab_hash: int | None = None, game_version: str | None = None) -> dict:
    type_map = {
        "STRIKE_IRONCLAD": "Attack",
        "DEFEND_IRONCLAD": "Skill",
        "ASCENDERS_BANE": "Curse",
        "BURN": "Status",
    }
    if card_types:
        type_map.update(card_types)
    card_entries = {}
    for idx, name in enumerate(vocab["categories"]["card"]["entries"]):
        if idx < 2:
            continue
        card_entries[str(idx)] = [{"type": type_map.get(name, "Attack"), "rarity": "Common"}]
    return {
        "schema": 1,
        "vocab_version": vocab["vocab_version"],
        "game_version": vocab["game_version"] if game_version is None else game_version,
        "vocab_hash": validate_vocab.canonical_hash(vocab) if vocab_hash is None else vocab_hash,
        "categories": {
            "card": card_entries,
        },
    }


def _make_removal_ratings(
    vocab: dict,
    *,
    ratings: dict[str, int] | None = None,
    curses: list[str] | None = None,
    strike: dict[str, list[str]] | None = None,
    defend: dict[str, list[str]] | None = None,
    vocab_hash: int | None = None,
    game_version: str | None = None,
) -> dict:
    default_ratings = {
        "STRIKE_IRONCLAD": 1,
        "DEFEND_IRONCLAD": 1,
        "ASCENDERS_BANE": 0,
    }
    if ratings is not None:
        default_ratings = ratings
    return {
        "version": 1,
        "vocab_hash": validate_vocab.canonical_hash(vocab) if vocab_hash is None else vocab_hash,
        "game_version": vocab["game_version"] if game_version is None else game_version,
        "ratings": default_ratings,
        "curses": ["ASCENDERS_BANE"] if curses is None else curses,
        "strike": {"IRONCLAD": ["STRIKE_IRONCLAD"]} if strike is None else strike,
        "defend": {"IRONCLAD": ["DEFEND_IRONCLAD"]} if defend is None else defend,
        "dropped": [],
    }


class TestCanonicalHash(unittest.TestCase):
    def test_matches_spire_vocab_hash_definition(self) -> None:
        obj = {"b": 2, "a": [1, "中文"]}
        # Deterministic int32 little-endian of sha256(canonical json)[:4]
        h = validate_vocab.canonical_hash(obj)
        self.assertIsInstance(h, int)
        self.assertTrue(-(2**31) <= h < 2**31)
        # Key order should not affect hash
        self.assertEqual(h, validate_vocab.canonical_hash({"a": [1, "中文"], "b": 2}))


class TestAppendOnlyCheck(unittest.TestCase):
    def test_valid_append_only_passes(self) -> None:
        base = _make_vocab()
        extended = _make_vocab(
            extra_cards=["HERMIT-STRIKE_HERMIT", "HERMIT-DEFEND_HERMIT"],
            extra_characters=["HERMIT-HERMIT"],
        )
        errors = validate_vocab.check_append_only(extended, base)
        self.assertEqual(errors, [])

    def test_category_mismatch_fails(self) -> None:
        base = _make_vocab()
        extended = _make_vocab()
        extended["categories"]["relic"] = {"entries": ["<PAD>", "<UNK>"], "retired": []}
        errors = validate_vocab.check_append_only(extended, base)
        self.assertTrue(any("category set" in e.lower() for e in errors), errors)

    def test_shrunk_category_fails(self) -> None:
        base = _make_vocab(extra_cards=["EXTRA_A"])
        shrunk = _make_vocab()
        errors = validate_vocab.check_append_only(shrunk, base)
        self.assertTrue(any("shrunk" in e.lower() for e in errors), errors)

    def test_modified_old_index_fails(self) -> None:
        base = _make_vocab()
        mutated = _make_vocab()
        mutated["categories"]["card"]["entries"][2] = "RENAMED_STRIKE"
        errors = validate_vocab.check_append_only(mutated, base)
        self.assertTrue(any("index 2" in e.lower() for e in errors), errors)


class TestConsistencyCheck(unittest.TestCase):
    def test_consistent_files_pass(self) -> None:
        vocab = _make_vocab()
        catalog = _make_catalog(vocab)
        rr = _make_removal_ratings(vocab)
        errors = validate_vocab.check_consistency(vocab, catalog, rr)
        self.assertEqual(errors, [])

    def test_vocab_hash_mismatch_fails(self) -> None:
        vocab = _make_vocab()
        catalog = _make_catalog(vocab, vocab_hash=12345)
        rr = _make_removal_ratings(vocab, vocab_hash=67890)
        errors = validate_vocab.check_consistency(vocab, catalog, rr)
        self.assertTrue(any("catalog.json" in e and "vocab_hash" in e for e in errors), errors)
        self.assertTrue(any("removal-ratings.json" in e and "vocab_hash" in e for e in errors), errors)

    def test_game_version_mismatch_fails(self) -> None:
        vocab = _make_vocab(game_version="v0.115.0")
        catalog = _make_catalog(vocab, game_version="v0.114.0")
        rr = _make_removal_ratings(vocab, game_version="v0.113.0")
        errors = validate_vocab.check_consistency(vocab, catalog, rr)
        self.assertTrue(any("catalog.json" in e and "game_version" in e for e in errors), errors)
        self.assertTrue(any("removal-ratings.json" in e and "game_version" in e for e in errors), errors)


class TestRemovalRatingsCoverage(unittest.TestCase):
    def test_valid_modded_character_coverage_passes(self) -> None:
        vocab = _make_vocab(
            extra_cards=["HERMIT-STRIKE_HERMIT", "HERMIT-DEFEND_HERMIT", "HERMIT-DEADEYE"],
            extra_characters=["HERMIT-HERMIT"],
        )
        catalog = _make_catalog(
            vocab,
            card_types={
                "HERMIT-STRIKE_HERMIT": "Attack",
                "HERMIT-DEFEND_HERMIT": "Skill",
                "HERMIT-DEADEYE": "Attack",
            },
        )
        rr = _make_removal_ratings(
            vocab,
            ratings={
                "STRIKE_IRONCLAD": 1,
                "DEFEND_IRONCLAD": 1,
                "ASCENDERS_BANE": 0,
                "HERMIT-STRIKE_HERMIT": 1,
                "HERMIT-DEFEND_HERMIT": 1,
                "HERMIT-DEADEYE": 4,
            },
            strike={"IRONCLAD": ["STRIKE_IRONCLAD"], "HERMIT-HERMIT": ["HERMIT-STRIKE_HERMIT"]},
            defend={"IRONCLAD": ["DEFEND_IRONCLAD"], "HERMIT-HERMIT": ["HERMIT-DEFEND_HERMIT"]},
        )
        errors, warnings = validate_vocab.check_removal_ratings_coverage(vocab, catalog, rr)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_missing_playable_card_rating_fails(self) -> None:
        vocab = _make_vocab(extra_cards=["HERMIT-DEADEYE"])
        catalog = _make_catalog(vocab, card_types={"HERMIT-DEADEYE": "Attack"})
        rr = _make_removal_ratings(vocab)
        errors, _ = validate_vocab.check_removal_ratings_coverage(vocab, catalog, rr)
        self.assertTrue(any("HERMIT-DEADEYE" in e for e in errors), errors)

    def test_missing_mod_char_strike_defend_fails(self) -> None:
        vocab = _make_vocab(extra_characters=["HERMIT-HERMIT"])
        catalog = _make_catalog(vocab)
        rr = _make_removal_ratings(vocab)
        errors, _ = validate_vocab.check_removal_ratings_coverage(vocab, catalog, rr)
        self.assertTrue(any("strike" in e and "HERMIT-HERMIT" in e for e in errors), errors)
        self.assertTrue(any("defend" in e and "HERMIT-HERMIT" in e for e in errors), errors)

    def test_empty_mod_char_starters_warns(self) -> None:
        vocab = _make_vocab(extra_characters=["SPECIAL-CHAR"])
        catalog = _make_catalog(vocab)
        rr = _make_removal_ratings(
            vocab,
            strike={"IRONCLAD": ["STRIKE_IRONCLAD"], "SPECIAL-CHAR": []},
            defend={"IRONCLAD": ["DEFEND_IRONCLAD"], "SPECIAL-CHAR": []},
        )
        errors, warnings = validate_vocab.check_removal_ratings_coverage(vocab, catalog, rr)
        self.assertEqual(errors, [])
        self.assertTrue(any("SPECIAL-CHAR" in w for w in warnings), warnings)


class TestHookSanity(unittest.TestCase):
    def test_sitecustomize_discovers_mod_characters(self) -> None:
        repo_root = SCRIPTS_DIR.parent
        sitecustomize_path = repo_root / "mod" / "py_hook" / "sitecustomize.py"
        with tempfile.TemporaryDirectory() as td:
            vdir = Path(td)
            vocab = _make_vocab(extra_characters=["HERMIT-HERMIT", "AWAKENED-AWAKENED"])
            (vdir / "vocab.json").write_text(json.dumps(vocab), encoding="utf-8")
            meta_before = list(sys.meta_path)
            errors = validate_vocab.check_sitecustomize_hook(sitecustomize_path, vdir, vocab)
            self.assertEqual(errors, [])
            # Must not pollute sys.meta_path
            self.assertEqual(len(sys.meta_path), len(meta_before))


class TestRepoHygiene(unittest.TestCase):
    def test_forbidden_files_detected(self) -> None:
        tracked = [
            "README.md",
            "mod/SpireAdvisorDownfall.dll",
            "mod/game.pck",
            "tools/run.exe",
            "mod/vocab/fair-localization-eng.json",
            "models/hermit.pt",
        ]
        errors = validate_vocab.check_tracked_files_hygiene(tracked)
        self.assertEqual(len(errors), 5, errors)

    def test_clean_tracked_files_pass(self) -> None:
        tracked = [
            "README.md",
            "mod/SpireAdvisorDownfallMain.cs",
            "mod/vocab/vocab.json",
            "scripts/validate_vocab.py",
        ]
        errors = validate_vocab.check_tracked_files_hygiene(tracked)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
