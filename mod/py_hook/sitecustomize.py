"""Data-driven runtime companion hook for SpireAdvisor inference server (Downfall).

Loaded automatically via PYTHONPATH injection from SpireAdvisorDownfall.dll without
modifying any file inside mods/SpireAdvisor/. Dynamically discovers the append-only
Downfall vocabulary hash and all Downfall character IDs from vocab/vocab.json.
"""
from __future__ import annotations

import importlib.abc
import os
import re
import sys
from pathlib import Path

FIRST_MOD_CHAR_ID = 11

# Optional friendly filename aliases (Chinese / common nicknames) for checkpoint auto-discovery.
_EXTRA_ALIASES: dict[str, tuple[str, ...]] = {
    "HERMIT": ("隐士", "枪手", "亡命之徒"),
    "AWAKENED": ("觉醒者",),
    "HEXAGHOST": ("六火", "六火亡魂"),
    "GUARDIAN": ("守护者",),
    "AUTOMATON": ("铜制机械人", "机械人"),
    "CHAMP": ("第一勇士", "勇士"),
    "SNECKO": ("异蛇",),
    "SLIMEBOSS": ("史莱姆老大", "史莱姆"),
    "GREMLIN": ("地精",),
    "COLLECTOR": ("收藏家",),
}


def _downfall_vocab_dir() -> Path | None:
    for env_key in ("SPIREADVISOR_DOWNFALL_VOCAB_DIR", "SPIREADVISOR_HERMIT_VOCAB_DIR"):
        env_dir = os.environ.get(env_key, "").strip()
        if env_dir:
            p = Path(env_dir)
            if p.is_dir():
                return p
    fallback = Path(__file__).resolve().parent.parent / "vocab"
    return fallback if fallback.is_dir() else None


def _discover_downfall_vocab(mod, vdir: Path) -> tuple[int, dict[int, str]] | None:
    vpath = vdir / "vocab.json"
    if not vpath.is_file():
        return None
    vocab_cls = getattr(mod, "Vocab", None)
    if vocab_cls is None:
        from spire.vocab import Vocab as vocab_cls  # type: ignore
    v = vocab_cls.load(vpath)
    vh = int(v.hash)
    chars = list(v["character"].entries)
    cid_map: dict[int, str] = {}
    for cid in range(FIRST_MOD_CHAR_ID, len(chars)):
        name = str(chars[cid]).strip()
        if name and not name.startswith("<"):
            cid_map[cid] = name
    return vh, cid_map


def _patch_infer(mod) -> None:
    if getattr(mod, "_downfall_companion_patched", False):
        return
    mod._downfall_companion_patched = True

    vdir = _downfall_vocab_dir()
    if vdir is None:
        return
    discovered = _discover_downfall_vocab(mod, vdir)
    if discovered is None:
        return
    vocab_hash, cid_to_char = discovered

    # 1. Accept the append-only Downfall vocabulary hash for all vanilla checkpoints
    if hasattr(mod, "COMPATIBLE_VOCAB_HASHES"):
        mod.COMPATIBLE_VOCAB_HASHES = frozenset(set(mod.COMPATIBLE_VOCAB_HASHES) | {vocab_hash})
    if hasattr(mod, "_KNOWN_VOCAB_VERSIONS") and isinstance(mod._KNOWN_VOCAB_VERSIONS, dict):
        mod._KNOWN_VOCAB_VERSIONS[vocab_hash] = f"STS2 + Downfall ({vdir.name})"

    # 2. Dynamically register every modded character found in vocab.json
    new_patterns = []
    alias_to_char: dict[str, str] = {}
    next_order = 6
    for cid, char_id in sorted(cid_to_char.items()):
        short = char_id.split("-")[0].strip().upper()
        low = short.lower()
        extras = _EXTRA_ALIASES.get(short, ())
        pat_parts = [rf"(?<![a-z]){re.escape(low)}(?![a-z])"] + [re.escape(a) for a in extras]
        new_patterns.append((char_id, re.compile("|".join(pat_parts))))

        for key in (char_id.upper(), char_id.upper().replace("-", "_"), short, f"THE_{short}"):
            alias_to_char[key] = char_id

        if hasattr(mod, "_KNOWN_CHARACTERS"):
            mod._KNOWN_CHARACTERS = frozenset(set(mod._KNOWN_CHARACTERS) | {char_id})
        if hasattr(mod, "_CHAR_DISPLAY_ORDER") and isinstance(mod._CHAR_DISPLAY_ORDER, dict):
            mod._CHAR_DISPLAY_ORDER.setdefault(char_id, next_order)
            next_order += 1

    if hasattr(mod, "_EXPLICIT_CHAR_PATTERNS") and new_patterns:
        mod._EXPLICIT_CHAR_PATTERNS = (*new_patterns, *tuple(mod._EXPLICIT_CHAR_PATTERNS))

    orig_norm = getattr(mod, "_normalize_character_name", None)
    if callable(orig_norm):
        def _patched_norm(val):
            res = orig_norm(val)
            if res is not None:
                return res
            if isinstance(val, str):
                up = val.strip().upper()
                if up in alias_to_char:
                    return alias_to_char[up]
            return None
        mod._normalize_character_name = _patched_norm

    # 3. Search SpireAdvisorDownfall/vocab/ alongside SpireAdvisor/vocab/
    orig_cand_vocab = getattr(mod, "candidate_vocab_dirs", None)
    if callable(orig_cand_vocab):
        def _patched_cand_vocab(ckpt_path, extra, vocab_dir=None):
            dirs = list(orig_cand_vocab(ckpt_path, extra, vocab_dir))
            if vdir not in dirs:
                dirs.insert(0, vdir)
            return dirs
        mod.candidate_vocab_dirs = _patched_cand_vocab

    orig_resolve_rr = getattr(mod, "resolve_removal_ratings", None)
    if callable(orig_resolve_rr):
        def _patched_resolve_rr(ckpt_path, vocab, extra_ratings, vocab_dir=None):
            if int(vocab.hash) == vocab_hash:
                hp = vdir / "removal-ratings.json"
                if hp.is_file():
                    return hp.resolve()
            return orig_resolve_rr(ckpt_path, vocab, extra_ratings, vocab_dir)
        mod.resolve_removal_ratings = _patched_resolve_rr

    # 4. Recognize Downfall character IDs even while a vanilla model (11-entry vocab) is active
    eng_cls = getattr(mod, "AdvisorEngine", None)
    if eng_cls is not None and hasattr(eng_cls, "_extract_frame_character"):
        orig_extract = eng_cls._extract_frame_character

        @staticmethod
        def _patched_extract(frame, vocab, *args, **kwargs):
            res = orig_extract(frame, vocab, *args, **kwargs)
            if res is not None:
                return res
            try:
                seats = frame.tables[int(mod.Table.SEATS)]
                if len(seats) > 0:
                    seat_idx = int(frame.glob[int(mod.G.VIEW_SEAT)]) if hasattr(mod, "G") else 0
                    si = seat_idx if seat_idx >= 0 else 0
                    cid = int(seats[min(si, len(seats) - 1), int(mod.SeatCol.CHARACTER_ID)])
                    if int(frame.vocab_hash) == vocab_hash and cid in cid_to_char:
                        return cid_to_char[cid]
            except Exception:
                pass
            return None

        eng_cls._extract_frame_character = _patched_extract


class _InferPostImportLoader(importlib.abc.Loader):
    def __init__(self, wrapped):
        self._wrapped = wrapped

    def create_module(self, spec):
        return self._wrapped.create_module(spec) if hasattr(self._wrapped, "create_module") else None

    def exec_module(self, module):
        self._wrapped.exec_module(module)
        _patch_infer(module)


class _InferPostImportFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname != "infer":
            return None
        idx = sys.meta_path.index(self)
        for finder in sys.meta_path[idx + 1 :]:
            if hasattr(finder, "find_spec"):
                spec = finder.find_spec(fullname, path, target)
                if spec is not None and spec.loader is not None:
                    spec.loader = _InferPostImportLoader(spec.loader)
                    return spec
        return None


if not any(isinstance(f, _InferPostImportFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _InferPostImportFinder())
