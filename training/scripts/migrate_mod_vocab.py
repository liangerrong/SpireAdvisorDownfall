"""Migrate a SpireNet checkpoint (.pt) across an append-only modded vocab that crosses 64-row padding boundaries
and/or adds new character/pool categories to StaticPrior.

Preserves all existing learned ID embeddings and StaticPrior MLP weights bit-identically at their new offsets,
and zero-initializes newly added ID rows and newly added one-hot feature columns.

Usage (from py/):
    python -B scripts/migrate_mod_vocab.py \
        --in ../models/ironclad-4m-ema.pt \
        --out ../models/downfall-4m-init.pt \
        --old-vocab ../host/vocab/vocab.json \
        --new-vocab ../host/vocab_downfall/vocab.json \
        --new-catalog ../host/vocab_downfall/catalog.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from spire.model import ModelConfig, SpireNet, model_config_dict
from spire.tokenize import TokenLayout, Tokenizer, TokenizerConfig
from spire.train import build
from spire.vocab import Catalog, DEFAULT_FEATURES, Vocab


def _assert_append_only(old_vocab: Vocab, new_vocab: Vocab) -> dict[str, list[str]]:
    if set(old_vocab.categories) != set(new_vocab.categories):
        raise ValueError("Vocab category sets differ")
    added: dict[str, list[str]] = {}
    for cat in sorted(old_vocab.categories):
        oe = old_vocab[cat].entries
        ne = new_vocab[cat].entries
        if len(ne) < len(oe):
            raise ValueError(f"Category {cat!r} shrank: {len(oe)} -> {len(ne)}")
        for i, name in enumerate(oe):
            if ne[i] != name:
                raise ValueError(f"Category {cat!r} ID {i} changed: {name!r} -> {ne[i]!r}")
        if len(ne) > len(oe):
            added[cat] = list(ne[len(oe) :])
    return added


def _remap_ids_weight(
    old_w: torch.Tensor,
    old_layout: TokenLayout,
    new_layout: TokenLayout,
) -> torch.Tensor:
    new_w = torch.zeros((new_layout.n_learned, old_w.shape[1]), dtype=old_w.dtype)
    for key, (old_off, old_rows) in old_layout.regions.items():
        if key not in new_layout.regions:
            raise ValueError(f"Region {key!r} missing in new TokenLayout")
        new_off, new_rows = new_layout.regions[key]
        if new_rows < old_rows:
            raise ValueError(f"Region {key!r} shrank: {old_rows} -> {new_rows}")
        new_w[new_off : new_off + old_rows].copy_(old_w[old_off : old_off + old_rows])
    return new_w


def _remap_static_first_linear(
    old_w: torch.Tensor,
    cat: str,
    old_vocab: Vocab,
    new_vocab: Vocab,
    new_in_features: int,
) -> torch.Tensor:
    spec = DEFAULT_FEATURES[cat]
    id_specs = [s for s in spec if s.kind == "id"]
    new_w = torch.zeros((old_w.shape[0], new_in_features), dtype=old_w.dtype)

    old_col = 0
    new_col = 0
    for s in id_specs:
        assert s.cat is not None
        osize = old_vocab.size(s.cat)
        nsize = new_vocab.size(s.cat)
        if nsize < osize:
            raise ValueError(f"Static id field {cat}.{s.name} ({s.cat}) shrank: {osize} -> {nsize}")
        new_w[:, new_col : new_col + osize].copy_(old_w[:, old_col : old_col + osize])
        old_col += osize
        new_col += nsize

    for s in spec:
        if s.kind in ("num", "bool"):
            new_w[:, new_col].copy_(old_w[:, old_col])
            old_col += 1
            new_col += 1
        elif s.kind == "multi":
            assert s.cat is not None
            osize = max(0, old_vocab.size(s.cat) - 2)
            nsize = max(0, new_vocab.size(s.cat) - 2)
            if nsize < osize:
                raise ValueError(f"Static multi field {cat}.{s.name} ({s.cat}) shrank: {osize} -> {nsize}")
            new_w[:, new_col : new_col + osize].copy_(old_w[:, old_col : old_col + osize])
            old_col += osize
            new_col += nsize

    if old_col != old_w.shape[1] or new_col != new_in_features:
        raise ValueError(
            f"Static MLP {cat} column count mismatch: mapped old {old_col}/{old_w.shape[1]}, new {new_col}/{new_in_features}"
        )
    return new_w


def _remap_state_dict(
    old_sd: dict[str, torch.Tensor],
    net: SpireNet,
    old_layout: TokenLayout,
    new_layout: TokenLayout,
    old_vocab: Vocab,
    new_vocab: Vocab,
) -> dict[str, torch.Tensor]:
    target_sd = net.state_dict()
    new_sd: dict[str, torch.Tensor] = {}
    remapped: list[str] = []
    for k, target_t in target_sd.items():
        if k not in old_sd:
            raise ValueError(f"Missing key in source checkpoint: {k}")
        src_t = old_sd[k]
        if tuple(src_t.shape) == tuple(target_t.shape):
            new_sd[k] = src_t.clone()
        elif k == "ids.weight":
            new_sd[k] = _remap_ids_weight(src_t, old_layout, new_layout)
            remapped.append(f"{k}: {tuple(src_t.shape)} -> {tuple(new_sd[k].shape)}")
        elif k.startswith("static.mlps.") and k.endswith(".0.weight"):
            cat = k.split(".")[2]
            new_sd[k] = _remap_static_first_linear(src_t, cat, old_vocab, new_vocab, target_t.shape[1])
            remapped.append(f"{k}: {tuple(src_t.shape)} -> {tuple(new_sd[k].shape)}")
        else:
            raise ValueError(f"Unexpected shape mismatch on {k}: {tuple(src_t.shape)} -> {tuple(target_t.shape)}")
    net.load_state_dict(new_sd, strict=True)
    return new_sd


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in", dest="src", type=Path, required=True)
    ap.add_argument("--out", dest="dst", type=Path, required=True)
    ap.add_argument("--old-vocab", type=Path, required=True)
    ap.add_argument("--new-vocab", type=Path, required=True)
    ap.add_argument("--new-catalog", type=Path, required=True)
    a = ap.parse_args()

    ck = torch.load(a.src, map_location="cpu", weights_only=False)
    extra = dict(ck["extra"])
    old_vocab = Vocab.load(a.old_vocab)
    new_vocab = Vocab.load(a.new_vocab)
    new_catalog = Catalog.load(a.new_catalog, new_vocab)

    added = _assert_append_only(old_vocab, new_vocab)

    tok_cfg_raw = dict(extra["tokenizer"])
    tok_cfg = build(TokenizerConfig, tok_cfg_raw)
    old_layout = Tokenizer(old_vocab, tok_cfg, native=False).layout
    new_layout = Tokenizer(new_vocab, tok_cfg, native=False).layout

    model_cfg = build(ModelConfig, extra["model_config"])
    net = SpireNet(new_layout, model_cfg, new_catalog).eval()

    out_ck: dict[str, Any] = {k: v for k, v in ck.items() if k not in ("ema", "model", "optimizer")}
    out_ck["ema"] = _remap_state_dict(ck["ema"], net, old_layout, new_layout, old_vocab, new_vocab)
    if "model" in ck:
        out_ck["model"] = _remap_state_dict(ck["model"], net, old_layout, new_layout, old_vocab, new_vocab)

    extra["vocab_migration_from"] = {
        "from_vocab_hash": int(extra["vocab_hash"]),
        "from_catalog_hash": int(extra["catalog_hash"]),
        "to_vocab_hash": int(new_vocab.hash),
        "to_catalog_hash": int(new_catalog.hash),
        "added_counts": {k: len(v) for k, v in added.items()},
    }
    extra["vocab"] = a.new_vocab.name
    extra["catalog"] = a.new_catalog.name
    extra["vocab_hash"] = int(new_vocab.hash)
    extra["catalog_hash"] = int(new_catalog.hash)
    extra["vocab_version"] = int(new_vocab.vocab_version)
    extra["game_version"] = new_vocab.game_version
    extra["model_config"] = model_config_dict(model_cfg)
    out_ck["extra"] = extra

    a.dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.dst.with_name(a.dst.name + ".tmp")
    torch.save(out_ck, tmp)
    os.replace(tmp, a.dst)

    print(
        json.dumps(
            {
                "ok": True,
                "src": str(a.src),
                "dst": str(a.dst),
                "n_learned": [old_layout.n_learned, new_layout.n_learned],
                "added_counts": {k: len(v) for k, v in added.items()},
                "new_vocab_hash": f"0x{new_vocab.hash & 0xFFFFFFFF:08X}",
                "new_catalog_hash": f"0x{new_catalog.hash & 0xFFFFFFFF:08X}",
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
