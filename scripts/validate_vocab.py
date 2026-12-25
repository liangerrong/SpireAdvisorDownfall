#!/usr/bin/env python3
"""Governance and consistency validator for SpireAdvisorDownfall vocab snapshots.

Validates:
  1. Vocab structure & append-only invariant against an optional baseline vocab.json.
  2. Cross-file consistency across vocab.json, catalog.json, and removal-ratings.json
     (canonical vocab_hash and game_version).
  3. removal-ratings.json card coverage and modded character (ID >= 11) strike/defend entries.
  4. Companion mod Python hook (mod/py_hook/sitecustomize.py) syntax and character discovery.
  5. Repository hygiene (no tracked copyrighted binaries or model weights).
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

FIRST_MOD_CHAR_ID = 11
PAD_NAME = "<PAD>"
UNK_NAME = "<UNK>"
FORBIDDEN_EXTENSIONS = frozenset({".dll", ".pck", ".exe", ".pt"})
FORBIDDEN_FILENAMES = frozenset({"fair-localization-eng.json"})


def canonical_json(obj: Any) -> bytes:
    """Canonical JSON matching spire.vocab.canonical_json (sorted keys, no whitespace, UTF-8)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def canonical_hash(obj: Any) -> int:
    """First 4 bytes of SHA-256 of canonical JSON, read as little-endian signed int32."""
    return int.from_bytes(hashlib.sha256(canonical_json(obj)).digest()[:4], "little", signed=True)


def check_vocab_structure(vocab: Mapping[str, Any]) -> list[str]:
    """Validate basic vocab.json schema invariants."""
    errors: list[str] = []
    cats = vocab.get("categories")
    if not isinstance(cats, Mapping) or not cats:
        return ["vocab.json: missing or empty 'categories' object"]
    for name, cat in cats.items():
        if not isinstance(cat, Mapping):
            errors.append(f"vocab.json: category '{name}' is not an object")
            continue
        entries = cat.get("entries")
        if not isinstance(entries, list) or len(entries) < 2:
            errors.append(f"vocab.json: category '{name}' entries must be a list of length >= 2")
            continue
        if entries[0] != PAD_NAME or entries[1] != UNK_NAME:
            errors.append(f"vocab.json: category '{name}' must start with [{PAD_NAME}, {UNK_NAME}]")
        if len(set(entries)) != len(entries):
            errors.append(f"vocab.json: category '{name}' contains duplicate entries")
    return errors


def check_append_only(vocab: Mapping[str, Any], baseline: Mapping[str, Any]) -> list[str]:
    """Verify vocab is strictly append-only relative to baseline."""
    errors: list[str] = []
    new_cats = vocab.get("categories", {})
    old_cats = baseline.get("categories", {})
    if not isinstance(new_cats, Mapping) or not isinstance(old_cats, Mapping):
        return ["append-only: missing 'categories' object in vocab or baseline"]

    new_keys = set(new_cats.keys())
    old_keys = set(old_cats.keys())
    if new_keys != old_keys:
        added = sorted(new_keys - old_keys)
        removed = sorted(old_keys - new_keys)
        errors.append(
            f"append-only: category set mismatch (added={added}, removed={removed})"
        )

    for cat_name in sorted(old_keys & new_keys):
        old_entries = old_cats[cat_name].get("entries", [])
        new_entries = new_cats[cat_name].get("entries", [])
        if len(new_entries) < len(old_entries):
            errors.append(
                f"append-only: category '{cat_name}' shrunk from {len(old_entries)} to {len(new_entries)}"
            )
            continue
        for idx, old_val in enumerate(old_entries):
            if new_entries[idx] != old_val:
                errors.append(
                    f"append-only: category '{cat_name}' modified at index {idx}: "
                    f"baseline={old_val!r}, current={new_entries[idx]!r}"
                )
    return errors


def check_consistency(
    vocab: Mapping[str, Any],
    catalog: Mapping[str, Any],
    removal_ratings: Mapping[str, Any],
) -> list[str]:
    """Verify vocab_hash, game_version, and catalog index bounds across all three files."""
    errors: list[str] = []
    expected_hash = canonical_hash(vocab)
    expected_version = str(vocab.get("game_version", "")).strip()

    if not expected_version:
        errors.append("vocab.json: missing or empty 'game_version'")

    for fname, doc in (("catalog.json", catalog), ("removal-ratings.json", removal_ratings)):
        doc_hash = doc.get("vocab_hash")
        if doc_hash != expected_hash:
            errors.append(
                f"{fname}: vocab_hash mismatch (expected {expected_hash}, got {doc_hash!r})"
            )
        doc_version = str(doc.get("game_version", "")).strip()
        if doc_version != expected_version:
            errors.append(
                f"{fname}: game_version mismatch (expected {expected_version!r}, got {doc_version!r})"
            )

    vocab_cats = vocab.get("categories", {})
    cat_cats = catalog.get("categories", {})
    if not isinstance(cat_cats, Mapping):
        errors.append("catalog.json: missing 'categories' object")
    else:
        for cat_name, entries in cat_cats.items():
            if cat_name not in vocab_cats:
                errors.append(f"catalog.json: category '{cat_name}' not found in vocab.json")
                continue
            max_size = len(vocab_cats[cat_name].get("entries", []))
            if not isinstance(entries, Mapping):
                errors.append(f"catalog.json: category '{cat_name}' is not an object")
                continue
            for key in entries:
                try:
                    idx = int(key)
                except ValueError:
                    errors.append(f"catalog.json: category '{cat_name}' has non-integer key {key!r}")
                    continue
                if not 0 <= idx < max_size:
                    errors.append(
                        f"catalog.json: category '{cat_name}' id {idx} out of bounds [0, {max_size})"
                    )
    return errors


def check_removal_ratings_coverage(
    vocab: Mapping[str, Any],
    catalog: Mapping[str, Any],
    removal_ratings: Mapping[str, Any],
) -> tuple[list[str], list[str]]:
    """Verify card rating coverage, curse consistency, and modded character starter entries."""
    errors: list[str] = []
    warnings: list[str] = []

    card_cat = vocab.get("categories", {}).get("card", {})
    card_entries: list[str] = list(card_cat.get("entries", []))
    retired_cards = set(card_cat.get("retired", []))
    valid_cards = {name for idx, name in enumerate(card_entries) if idx >= 2}

    cat_cards = catalog.get("categories", {}).get("card", {})
    status_cards: set[str] = set()
    curse_cards: set[str] = set()
    for idx, name in enumerate(card_entries):
        if idx < 2:
            continue
        levels = cat_cards.get(str(idx))
        if isinstance(levels, list) and levels and isinstance(levels[0], Mapping):
            ctype = levels[0].get("type")
            if ctype == "Status":
                status_cards.add(name)
            elif ctype == "Curse":
                curse_cards.add(name)

    ratings = removal_ratings.get("ratings")
    if not isinstance(ratings, Mapping):
        return (["removal-ratings.json: missing 'ratings' object"], warnings)

    rated_set = set(ratings.keys())
    expected_rated = {
        name
        for name in valid_cards
        if name not in retired_cards and name not in status_cards
    }
    missing_ratings = sorted(expected_rated - rated_set)
    if missing_ratings:
        sample = ", ".join(missing_ratings[:20])
        suffix = f" (+{len(missing_ratings) - 20} more)" if len(missing_ratings) > 20 else ""
        errors.append(
            f"removal-ratings.json: {len(missing_ratings)} removable/playable card(s) missing from ratings: {sample}{suffix}"
        )

    unknown_ratings = sorted(rated_set - valid_cards)
    if unknown_ratings:
        sample = ", ".join(unknown_ratings[:20])
        errors.append(
            f"removal-ratings.json: {len(unknown_ratings)} rated card(s) not in vocab.json: {sample}"
        )

    curses_list = removal_ratings.get("curses", [])
    if not isinstance(curses_list, list):
        errors.append("removal-ratings.json: 'curses' must be a list")
    else:
        curses_set = set(curses_list)
        unknown_curses = sorted(curses_set - valid_cards)
        if unknown_curses:
            errors.append(
                f"removal-ratings.json: curses not in vocab.json: {', '.join(unknown_curses)}"
            )
        missing_curses = sorted(curse_cards - curses_set)
        if missing_curses:
            errors.append(
                f"removal-ratings.json: catalog Curse card(s) missing from curses list: {', '.join(missing_curses)}"
            )

    char_entries: list[str] = list(
        vocab.get("categories", {}).get("character", {}).get("entries", [])
    )
    mod_chars = [
        name
        for cid, name in enumerate(char_entries)
        if cid >= FIRST_MOD_CHAR_ID and isinstance(name, str) and name.strip() and not name.startswith("<")
    ]

    for section in ("strike", "defend"):
        mapping = removal_ratings.get(section)
        if not isinstance(mapping, Mapping):
            errors.append(f"removal-ratings.json: missing '{section}' object")
            continue
        for char_id in mod_chars:
            if char_id not in mapping:
                errors.append(
                    f"removal-ratings.json: modded character '{char_id}' missing from '{section}'"
                )
                continue
            card_list = mapping[char_id]
            if not isinstance(card_list, list):
                errors.append(
                    f"removal-ratings.json: '{section}.{char_id}' must be a list"
                )
                continue
            if not card_list:
                warnings.append(
                    f"removal-ratings.json: modded character '{char_id}' has empty '{section}' list (non-standard starters)"
                )
                continue
            bad_cards = [c for c in card_list if c not in valid_cards]
            if bad_cards:
                errors.append(
                    f"removal-ratings.json: '{section}.{char_id}' references unknown card(s): {', '.join(bad_cards)}"
                )

    return errors, warnings


@dataclass(frozen=True)
class _StubCategory:
    entries: tuple[str, ...]


class _StubVocab:
    def __init__(self, obj: Mapping[str, Any]) -> None:
        self.hash = canonical_hash(obj)
        self._cats = {
            name: _StubCategory(tuple(cat["entries"]))
            for name, cat in obj["categories"].items()
        }

    @classmethod
    def load(cls, path: str | Path) -> "_StubVocab":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def __getitem__(self, key: str) -> _StubCategory:
        return self._cats[key]


def check_sitecustomize_hook(
    sitecustomize_path: Path,
    vocab_dir: Path,
    vocab: Mapping[str, Any],
) -> list[str]:
    """Verify sitecustomize.py parses cleanly and discovers all ID >= 11 characters."""
    errors: list[str] = []
    if not sitecustomize_path.is_file():
        return [f"hook: sitecustomize.py not found at {sitecustomize_path}"]

    source = sitecustomize_path.read_text(encoding="utf-8")
    try:
        ast.parse(source, filename=str(sitecustomize_path))
    except SyntaxError as exc:
        return [f"hook: syntax error in {sitecustomize_path}: {exc}"]

    saved_meta_path = list(sys.meta_path)
    try:
        spec = importlib.util.spec_from_file_location("_validate_sitecustomize", sitecustomize_path)
        if spec is None or spec.loader is None:
            return [f"hook: unable to load module spec for {sitecustomize_path}"]
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as exc:
        return [f"hook: failed to execute {sitecustomize_path}: {exc}"]
    finally:
        sys.meta_path[:] = saved_meta_path

    discover_fn = getattr(module, "_discover_downfall_vocab", None)
    if not callable(discover_fn):
        return ["hook: sitecustomize.py missing callable '_discover_downfall_vocab'"]

    stub_infer_mod = SimpleNamespace(Vocab=_StubVocab)
    try:
        result = discover_fn(stub_infer_mod, vocab_dir)
    except Exception as exc:
        return [f"hook: _discover_downfall_vocab raised {type(exc).__name__}: {exc}"]

    if result is None:
        return [f"hook: _discover_downfall_vocab returned None for {vocab_dir}"]

    discovered_hash, discovered_chars = result
    expected_hash = canonical_hash(vocab)
    if int(discovered_hash) != expected_hash:
        errors.append(
            f"hook: discovered vocab_hash {discovered_hash} != expected {expected_hash}"
        )

    char_entries = vocab.get("categories", {}).get("character", {}).get("entries", [])
    expected_chars = {
        cid: str(name).strip()
        for cid, name in enumerate(char_entries)
        if cid >= FIRST_MOD_CHAR_ID and str(name).strip() and not str(name).strip().startswith("<")
    }
    if dict(discovered_chars) != expected_chars:
        errors.append(
            f"hook: discovered characters {discovered_chars} != expected {expected_chars}"
        )
    return errors


def check_tracked_files_hygiene(tracked_files: Sequence[str]) -> list[str]:
    """Check a list of git-tracked relative paths against forbidden binary/copyright patterns."""
    errors: list[str] = []
    for rel_path in tracked_files:
        p = Path(rel_path)
        if p.name.lower() in FORBIDDEN_FILENAMES:
            errors.append(f"repo-hygiene: forbidden file tracked in git: {rel_path}")
        elif p.suffix.lower() in FORBIDDEN_EXTENSIONS:
            errors.append(f"repo-hygiene: forbidden binary/weight tracked in git: {rel_path}")
    return errors


def check_repo_hygiene(repo_root: Path) -> list[str]:
    """Run `git ls-files` in repo_root and verify no forbidden files are tracked."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
    except Exception as exc:
        return [f"repo-hygiene: failed to run git ls-files in {repo_root}: {exc}"]
    tracked = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return check_tracked_files_hygiene(tracked)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    default_repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Validate SpireAdvisorDownfall vocab, catalog, removal-ratings, hook, and repo hygiene."
    )
    parser.add_argument(
        "--vocab-dir",
        type=Path,
        default=default_repo_root / "mod" / "vocab",
        help="Directory containing vocab.json, catalog.json, and removal-ratings.json.",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Optional baseline vocab.json for append-only invariant validation.",
    )
    parser.add_argument(
        "--sitecustomize",
        type=Path,
        default=default_repo_root / "mod" / "py_hook" / "sitecustomize.py",
        help="Path to companion mod sitecustomize.py.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=default_repo_root,
        help="Git repository root for tracked-file hygiene checks.",
    )
    parser.add_argument(
        "--skip-hook-check",
        action="store_true",
        help="Skip sitecustomize.py sanity check.",
    )
    parser.add_argument(
        "--skip-repo-hygiene",
        action="store_true",
        help="Skip git ls-files repo hygiene check.",
    )
    args = parser.parse_args(argv)

    vocab_path = args.vocab_dir / "vocab.json"
    catalog_path = args.vocab_dir / "catalog.json"
    rr_path = args.vocab_dir / "removal-ratings.json"

    for required in (vocab_path, catalog_path, rr_path):
        if not required.is_file():
            print(f"[FAIL] Missing required file: {required}", file=sys.stderr)
            return 1

    vocab = _load_json(vocab_path)
    catalog = _load_json(catalog_path)
    removal_ratings = _load_json(rr_path)

    all_errors: list[str] = []
    all_warnings: list[str] = []

    def _report(name: str, errs: list[str], warns: list[str] | None = None) -> None:
        warns = warns or []
        all_errors.extend(errs)
        all_warnings.extend(warns)
        status = "FAIL" if errs else ("WARN" if warns else "PASS")
        print(f"[{status}] {name}")
        for w in warns:
            print(f"  WARN: {w}")
        for e in errs:
            print(f"  ERROR: {e}")

    _report("vocab-structure", check_vocab_structure(vocab))

    if args.baseline is not None:
        if not args.baseline.is_file():
            _report("append-only", [f"append-only: baseline not found at {args.baseline}"])
        else:
            baseline = _load_json(args.baseline)
            _report("append-only", check_append_only(vocab, baseline))

    _report("cross-file-consistency", check_consistency(vocab, catalog, removal_ratings))

    cov_errs, cov_warns = check_removal_ratings_coverage(vocab, catalog, removal_ratings)
    _report("removal-ratings-coverage", cov_errs, cov_warns)

    if not args.skip_hook_check:
        _report(
            "sitecustomize-hook",
            check_sitecustomize_hook(args.sitecustomize, args.vocab_dir, vocab),
        )

    if not args.skip_repo_hygiene:
        _report("repo-hygiene", check_repo_hygiene(args.repo_root))

    print(
        f"\nSummary: vocab_hash={canonical_hash(vocab)}, "
        f"game_version={vocab.get('game_version')}, "
        f"errors={len(all_errors)}, warnings={len(all_warnings)}"
    )
    return 1 if all_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
