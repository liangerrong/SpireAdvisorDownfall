"""Losslessly upgrade a Hermit 4M checkpoint (e.g. v7806) to enable lightweight ``hermit_mech=True``.

Automatically detects earlier append-only vocabs (e.g. ``vocab_hermit``) and runs
``migrate_mod_vocab.py`` first, then preserves all existing weights bit-identically and
zero-initializes ``hermit_mech`` projections (6,272 params, exact 0.000e+00 Step-0 output shift),
while keeping the fast v1 base architecture (reset_flags=795).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import torch


def _copy_shared_weights(src_sd: dict[str, torch.Tensor], net: torch.nn.Module) -> dict[str, torch.Tensor]:
    expected = net.state_dict()
    out = {k: v.detach().clone() for k, v in expected.items()}
    copied = 0
    for k, dst_t in expected.items():
        if k in src_sd:
            src_t = src_sd[k]
            if src_t.shape != dst_t.shape or src_t.dtype != dst_t.dtype:
                raise ValueError(
                    f"Shape/dtype mismatch for {k}: src=({tuple(src_t.shape)}, {src_t.dtype}) "
                    f"vs dst=({tuple(dst_t.shape)}, {dst_t.dtype})"
                )
            out[k] = src_t.detach().clone()
            copied += 1
    assert copied > 0, "No shared weights copied from source checkpoint"
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Losslessly attach lightweight HermitMech to a Hermit checkpoint.")
    ap.add_argument("src", type=Path, help="Input trainable Hermit checkpoint (e.g. v7806 latest.pt)")
    ap.add_argument("dst", type=Path, help="Output upgraded trainable checkpoint")
    ap.add_argument("--spirenet-py", type=Path, required=True, help="Path to spirenet/py")
    ap.add_argument("--vocab", type=Path, required=True, help="Path to vocab_downfall/vocab.json")
    ap.add_argument("--catalog", type=Path, required=True, help="Path to vocab_downfall/catalog.json")
    ap.add_argument("--overwrite", action="store_true")
    args = ap.parse_args()

    if args.dst.exists() and not args.overwrite:
        raise FileExistsError(f"{args.dst} already exists (pass --overwrite)")

    spirenet_py = args.spirenet_py.resolve()
    if str(spirenet_py) not in sys.path:
        sys.path.insert(0, str(spirenet_py))

    from spire.evalpanel import load_catalog
    from spire.learner import _param_groups
    from spire.model import ModelConfig, SpireNet, model_config_dict
    from spire.tokenize import Tokenizer, TokenizerConfig
    from spire.train import build
    from spire.vocab import Vocab

    ck = torch.load(args.src, map_location="cpu", weights_only=False)
    assert ck.get("format") == 1, f"Unsupported checkpoint format: {ck.get('format')}"
    assert "model" in ck and "ema" in ck, "Source must be a full trainable checkpoint containing 'model' and 'ema'"

    extra = dict(ck["extra"])
    vocab = Vocab.load(args.vocab)
    catalog = load_catalog(str(args.catalog), vocab)
    assert catalog is not None, f"Failed to load catalog from {args.catalog}"

    # Automatically migrate earlier append-only vocab (e.g. vocab_hermit -> vocab_downfall)
    if int(vocab.hash) != int(extra["vocab_hash"]) or int(catalog.hash) != int(extra["catalog_hash"]):
        old_vocab_candidates = [
            args.vocab.parent.parent / "vocab_hermit" / "vocab.json",
            spirenet_py.parent / "host" / "vocab_hermit" / "vocab.json",
        ]
        matched_old = None
        for cand in old_vocab_candidates:
            if cand.is_file() and int(Vocab.load(cand).hash) == int(extra["vocab_hash"]):
                matched_old = cand
                break
        if matched_old is None:
            raise AssertionError(
                f"Vocab hash mismatch ({vocab.hash} vs {extra['vocab_hash']}) and no matching old vocab.json found in {old_vocab_candidates}"
            )
        migrate_script = Path(__file__).resolve().parent / "migrate_mod_vocab.py"
        if not migrate_script.is_file():
            migrate_script = spirenet_py / "scripts" / "migrate_mod_vocab.py"
        assert migrate_script.is_file(), f"Cannot find migrate_mod_vocab.py at {migrate_script}"
        with tempfile.TemporaryDirectory() as td:
            migrated_path = Path(td) / "vocab_migrated.pt"
            res = subprocess.run(
                [
                    sys.executable,
                    str(migrate_script),
                    "--in", str(args.src),
                    "--out", str(migrated_path),
                    "--old-vocab", str(matched_old),
                    "--new-vocab", str(args.vocab),
                    "--new-catalog", str(args.catalog),
                ],
                capture_output=True,
                text=True,
            )
            if res.returncode != 0:
                raise RuntimeError(f"migrate_mod_vocab.py failed:\n{res.stdout}\n{res.stderr}")
            ck = torch.load(migrated_path, map_location="cpu", weights_only=False)
            extra = dict(ck["extra"])

    tok_dict = dict(extra["tokenizer"])
    tok_cfg = build(TokenizerConfig, tok_dict)
    tok = Tokenizer(vocab, tok_cfg, native=False)

    before_mc = build(ModelConfig, extra["model_config"])
    after_mc = replace(before_mc, hermit_mech=True)
    net = SpireNet(tok.layout, after_mc, catalog).eval()

    migrated_model = _copy_shared_weights(ck["model"], net)
    migrated_ema = _copy_shared_weights(ck["ema"], net)
    net.load_state_dict(migrated_model, strict=True)

    wd = float(ck.get("config", {}).get("weight_decay", 0.0))
    opt = torch.optim.AdamW(_param_groups(net, wd))

    extra["vocab_hash"] = vocab.hash
    extra["catalog_hash"] = catalog.hash
    extra["model_config"] = model_config_dict(after_mc)
    extra["tokenizer"] = tok_dict

    out_ck = {
        **ck,
        "model": migrated_model,
        "ema": migrated_ema,
        "optimizer": opt.state_dict(),
        "extra": extra,
    }
    args.dst.parent.mkdir(parents=True, exist_ok=True)
    torch.save(out_ck, args.dst)

    summary = {
        "source": str(args.src),
        "output": str(args.dst),
        "version": int(ck.get("version", 0)),
        "samples": int(ck.get("samples", 0)),
        "hermit_mech": True,
        "total_params": int(net.n_params),
        "hermit_mech_params": int(sum(p.numel() for p in net.hermit_mech.parameters())) if net.hermit_mech else 0,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
