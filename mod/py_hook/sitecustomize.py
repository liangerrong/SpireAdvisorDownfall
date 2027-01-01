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
_HERMIT_MECH_AVAILABLE = False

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

    # 5. Upstream-safe fallback: if HermitMech fails to mount after an upstream SpireAdvisor update,
    #    automatically fall back to a vanilla Hermit checkpoint (e.g. HERMIT-4m-ema-vanilla.pt) and
    #    stock inference path instead of crashing the server.
    orig_load_model = getattr(mod, "load_model", None)
    if callable(orig_load_model):
        def _find_vanilla_hermit_fallback(failed_path: Path) -> Path | None:
            parent = failed_path.parent
            if not parent.is_dir():
                return None
            # Priority 1: explicit vanilla/backup filenames next to the failed checkpoint
            for name in (
                f"{failed_path.stem}-vanilla.pt",
                "HERMIT-4m-ema-vanilla.pt",
                "HERMIT-4m-ema-v7806.pt",
            ):
                cand = parent / name
                if cand.is_file() and cand.resolve() != failed_path.resolve():
                    return cand
            # Priority 2: any other Hermit .pt in the same directory that does not require hermit_mech
            try:
                import torch
                for cand in sorted(parent.glob("*.pt")):
                    if cand.resolve() == failed_path.resolve():
                        continue
                    if "hermit" not in cand.stem.lower() and "隐士" not in cand.stem:
                        continue
                    ck = torch.load(cand, map_location="cpu", weights_only=True)
                    mc = (ck.get("extra") or {}).get("model_config") or {}
                    if not mc.get("hermit_mech", False):
                        return cand
            except Exception:
                pass
            return None

        def _patched_load_model(ckpt, *args, **kwargs):
            ckpt_p = Path(ckpt)
            try:
                return orig_load_model(ckpt, *args, **kwargs)
            except Exception as exc:
                # Only trigger fallback when loading a hermit_mech checkpoint failed due to incompatibility
                need_hm = False
                try:
                    import torch
                    if ckpt_p.is_file():
                        ck = torch.load(ckpt_p, map_location="cpu", weights_only=True)
                        mc = (ck.get("extra") or {}).get("model_config") or {}
                        need_hm = bool(mc.get("hermit_mech", False))
                except Exception:
                    pass
                if need_hm or (not _HERMIT_MECH_AVAILABLE and "hermit" in ckpt_p.stem.lower()):
                    fb = _find_vanilla_hermit_fallback(ckpt_p)
                    if fb is not None:
                        print(
                            f"[SpireAdvisorDownfall] HermitMech incompatible with current SpireAdvisor ({exc}); "
                            f"falling back to vanilla checkpoint: {fb.name}",
                            file=sys.stderr,
                            flush=True,
                        )
                        return orig_load_model(fb, *args, **kwargs)
                raise

        mod.load_model = _patched_load_model


class _InferPostImportLoader(importlib.abc.Loader):
    def __init__(self, wrapped, patch_fn):
        self._wrapped = wrapped
        self._patch_fn = patch_fn

    def create_module(self, spec):
        return self._wrapped.create_module(spec) if hasattr(self._wrapped, "create_module") else None

    def exec_module(self, module):
        self._wrapped.exec_module(module)
        self._patch_fn(module)


def _patch_spire_model(mod) -> None:
    global _HERMIT_MECH_AVAILABLE
    if getattr(mod, "_downfall_hermit_mech_patched", False):
        return
    mod._downfall_hermit_mech_patched = True

    try:
        import torch
        hook_dir = str(Path(__file__).resolve().parent)
        if hook_dir not in sys.path:
            sys.path.insert(0, hook_dir)
        from hermit_mech import HermitMech
    except Exception as exc:
        _HERMIT_MECH_AVAILABLE = False
        print(f"[SpireAdvisorDownfall] HermitMech disabled (import failed: {exc}); using stock inference.", file=sys.stderr)
        return

    mcfg_cls = getattr(mod, "ModelConfig", None)
    net_cls = getattr(mod, "SpireNet", None)
    if mcfg_cls is None or net_cls is None or not hasattr(net_cls, "_forward"):
        _HERMIT_MECH_AVAILABLE = False
        print("[SpireAdvisorDownfall] Upstream SpireAdvisor changed SpireNet API; HermitMech disabled.", file=sys.stderr)
        return

    # 1. Accept optional ``hermit_mech: bool = False`` on frozen ModelConfig without altering stock defaults
    if not hasattr(mcfg_cls, "hermit_mech"):
        import dataclasses
        mcfg_cls.hermit_mech = False
        if hasattr(mcfg_cls, "__annotations__") and isinstance(mcfg_cls.__annotations__, dict):
            mcfg_cls.__annotations__["hermit_mech"] = bool
        if hasattr(mcfg_cls, "__dataclass_fields__") and isinstance(mcfg_cls.__dataclass_fields__, dict):
            f_hm = dataclasses.field(default=False)
            f_hm.name = "hermit_mech"
            f_hm.type = bool
            f_hm._field_type = dataclasses._FIELD
            mcfg_cls.__dataclass_fields__["hermit_mech"] = f_hm
        orig_cfg_init = mcfg_cls.__init__

        def _patched_cfg_init(self, *args, **kwargs):
            hm = bool(kwargs.pop("hermit_mech", False))
            orig_cfg_init(self, *args, **kwargs)
            object.__setattr__(self, "hermit_mech", hm)

        mcfg_cls.__init__ = _patched_cfg_init

    orig_cfg_dict = getattr(mod, "model_config_dict", None)
    if callable(orig_cfg_dict):
        def _patched_cfg_dict(config):
            d = orig_cfg_dict(config)
            if getattr(config, "hermit_mech", False):
                d["hermit_mech"] = True
            return d
        mod.model_config_dict = _patched_cfg_dict

    # 2. Mount HermitMech via blocks[0] pre-hook + out_norm post-hook (bit-exact with spirenet training)
    orig_net_init = net_cls.__init__
    orig_net_forward = net_cls._forward

    def _patched_net_init(self, layout, config, *args, **kwargs):
        global _HERMIT_MECH_AVAILABLE
        orig_net_init(self, layout, config, *args, **kwargs)
        self._hm_batch = None
        self._hm_post = None
        if getattr(config, "hermit_mech", False):
            if not (hasattr(self, "blocks") and len(self.blocks) > 0 and hasattr(self, "out_norm")):
                _HERMIT_MECH_AVAILABLE = False
                raise RuntimeError("Upstream SpireNet missing blocks[0] or out_norm; cannot mount HermitMech")
            catalog = kwargs.get("catalog")
            if catalog is None and len(args) >= 1:
                catalog = args[0]
            with torch.random.fork_rng(devices=[]):
                self.hermit_mech = HermitMech(layout, catalog, config.d_model)

            def _pre_blk0(_module, inp):
                if self._hm_batch is None:
                    return None
                h = inp[0]
                hm_tok, hm_post = self.hermit_mech(self._hm_batch, h.dtype)
                self._hm_post = hm_post
                return (h + hm_tok, *inp[1:])

            def _post_out_norm(_module, _inp, output):
                hm_post = self._hm_post
                if hm_post is None:
                    return None
                B, T, d = output.shape
                hm_glob_idx = torch.arange(B, device=output.device) * T
                return output.reshape(B * T, d).index_add(0, hm_glob_idx, hm_post.to(output.dtype)).view(B, T, d)

            self.blocks[0].register_forward_pre_hook(_pre_blk0)
            self.out_norm.register_forward_hook(_post_out_norm)
        else:
            self.hermit_mech = None

    def _patched_net_forward(self, batch, *args, **kwargs):
        if getattr(self, "hermit_mech", None) is None:
            return orig_net_forward(self, batch, *args, **kwargs)
        self._hm_batch = batch
        self._hm_post = None
        try:
            return orig_net_forward(self, batch, *args, **kwargs)
        finally:
            self._hm_batch = None
            self._hm_post = None

    net_cls.__init__ = _patched_net_init
    net_cls._forward = _patched_net_forward
    _HERMIT_MECH_AVAILABLE = True


class _InferPostImportFinder(importlib.abc.MetaPathFinder):
    _TARGETS = {
        "infer": _patch_infer,
        "spire.model": _patch_spire_model,
    }

    def find_spec(self, fullname, path, target=None):
        patch_fn = self._TARGETS.get(fullname)
        if patch_fn is None:
            return None
        idx = sys.meta_path.index(self)
        for finder in sys.meta_path[idx + 1 :]:
            if hasattr(finder, "find_spec"):
                spec = finder.find_spec(fullname, path, target)
                if spec is not None and spec.loader is not None:
                    spec.loader = _InferPostImportLoader(spec.loader, patch_fn)
                    return spec
        return None


if not any(isinstance(f, _InferPostImportFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _InferPostImportFinder())
