"""Lightweight zero-initialized Hermit Dead On & Curse/Concentration tactical encoder (``model.hermit_mech``).

Pure-Python, 100% static-padded tensor module (ZERO C# host / wire / tokenizer / vocab changes,
ZERO ``.item()``, ZERO Python loops, CUDA-graph safe, exact ``0.0`` Step-0 lossless migration).

Injects two zero-initialized residual deltas:
  - ``delta_tok`` ``(B, T, d)`` added before ``self.blocks[0]``:
      * 12-dim per-hand-card Dead On positioning / 1-step alignment / Curse / Bruise features
      * 8-dim global Hermit tactical summary added onto each sample's GLOBAL token (slot 0)
  - ``delta_post`` ``(B, d)`` added onto ``h[:, 0]`` (GLOBAL token) right after ``self.out_norm(h)``.

Because the module attaches strictly at ``self.blocks[0]`` and ``self.out_norm``, the companion mod's
``py_hook/sitecustomize.py`` can mount the exact same module inside unmodified stock ``SpireAdvisor``
with bit-identical inference parity (``0.000e+00``).
"""
from __future__ import annotations

from typing import Any, Mapping

import numpy as np
import torch
from torch import Tensor, nn

from spire.schema import CardCol, CostFlag, G, HandFlag, Zone, PowerCol, SeatCol
from spire.tokenize import Ent

HERMIT_CARD_DIM = 12
HERMIT_GLOBAL_DIM = 8

# Fallback Dead On card names if catalog text is unavailable (auto-parsed from catalog.json when present).
_FALLBACK_DEAD_ON_CARDS = frozenset((
    "HERMIT-CALLED_SHOT", "HERMIT-CHEAT", "HERMIT-COMBO", "HERMIT-CRACKSHOT",
    "HERMIT-CURSED_SKULL", "HERMIT-DEADEYE", "HERMIT-DEATHWISH", "HERMIT-DIVE",
    "HERMIT-ENERVATE", "HERMIT-GHOSTLY_PRESENCE", "HERMIT-HAIR_TRIGGER",
    "HERMIT-HEADSHOT", "HERMIT-IMPENDING_DOOM", "HERMIT-ITCHY_TRIGGER",
    "HERMIT-RICOCHET", "HERMIT-ROUGHHOUSE", "HERMIT-RUBBER_BULLET",
    "HERMIT-SCAVENGE", "HERMIT-SHARE_THE_LOAD", "HERMIT-SMOKING_BARREL",
    "HERMIT-SNAPSHOT", "HERMIT-SNIPE", "HERMIT-VANTAGE",
))


def _build_card_flags(vocab: Any, catalog: Any) -> np.ndarray:
    """Build ``(n_cards, 4)`` uint8 lookup table: ``[is_dead_on, is_curse, is_curse_synergy, is_bruise]``."""
    n_cards = vocab.size("card") if vocab is not None else 1
    flags = np.zeros((max(n_cards, 1), 4), dtype=np.uint8)
    if vocab is None:
        return flags

    card_idx = vocab["card"].index
    entries = getattr(catalog, "entries", {}).get("card", {}) if catalog is not None else {}
    if entries:
        for cid, levels in entries.items():
            if not levels or cid >= n_cards:
                continue
            d = levels[0]
            txt_up = str(d.get("text", "")).upper()
            ctype = str(d.get("type", ""))
            if ctype == "Curse":
                flags[cid, 1] = 1
            name = vocab["card"].entries[cid] if cid < len(vocab["card"].entries) else ""
            is_hermit_pool = ("HERMIT" in name) or ("HERMIT" in str(d.get("pool", ""))) or (d.get("character") == "HERMIT-HERMIT")
            if is_hermit_pool:
                if "DEAD ON" in txt_up:
                    flags[cid, 0] = 1
                if "CURSE" in txt_up:
                    flags[cid, 2] = 1
                if "BRUISE" in txt_up:
                    flags[cid, 3] = 1
    else:
        for name in _FALLBACK_DEAD_ON_CARDS:
            cid = card_idx.get(name)
            if cid is not None and cid < n_cards:
                flags[cid, 0] = 1
    return flags


class HermitMech(nn.Module):
    """Lightweight Hermit Dead On / Curse / Concentration / Rugged / Bruise residual encoder."""

    def __init__(self, layout: Any, catalog: Any, d_model: int) -> None:
        super().__init__()
        self.d_model = int(d_model)
        vocab = getattr(catalog, "vocab", None) if catalog is not None else None
        if vocab is None:
            vocab = getattr(layout, "vocab", None)

        # Layout column slots (all static ints from TokenLayout)
        self._g_in_combat = layout.slot(Ent.GLOBAL, G.IN_COMBAT)
        self._dec_acting_seat = layout.slot(Ent.DECISION, G.ACTING_SEAT)
        self._s_seat = layout.slot(Ent.SEAT, SeatCol.SEAT)
        self._s_energy = layout.slot(Ent.SEAT, SeatCol.ENERGY)
        self._c_id = layout.slot(Ent.CARD, CardCol.CARD_ID)
        self._c_zone = layout.slot(Ent.CARD, CardCol.ZONE)
        self._c_pos = layout.slot(Ent.CARD, CardCol.POS)
        self._c_cost = layout.slot(Ent.CARD, CardCol.ENERGY_COST)
        self._c_cflags = layout.slot(Ent.CARD, CardCol.COST_FLAGS)
        self._c_hflags = layout.slot(Ent.CARD, CardCol.HAND_FLAGS)
        self._c_seat = layout.slot(Ent.CARD, CardCol.SEAT)
        self._p_id = layout.slot(Ent.POWER, PowerCol.POWER_ID)
        self._p_amt = layout.slot(Ent.POWER, PowerCol.AMOUNT)

        # Vocab lookup tables (non-persistent buffers: rebuilt deterministically from vocab/catalog)
        card_flags = _build_card_flags(vocab, catalog)
        self._n_cards = card_flags.shape[0]
        self.register_buffer("_card_flags", torch.from_numpy(card_flags), persistent=False)

        p_idx = vocab["power"].index if vocab is not None and "power" in vocab.categories else {}
        self._pid_conc = int(p_idx.get("HERMIT-CONCENTRATION_POWER", -1))
        self._pid_rugged = int(p_idx.get("HERMIT-RUGGED_POWER", -1))
        self._pid_bruise = int(p_idx.get("HERMIT-BRUISE_POWER", -1))

        # Strictly zero-initialized bias-free linear projections -> exact 0.0 Step-0 parity
        self.card_in = nn.Linear(HERMIT_CARD_DIM, d_model, bias=False)
        self.global_pre = nn.Linear(HERMIT_GLOBAL_DIM, d_model, bias=False)
        self.global_post = nn.Linear(HERMIT_GLOBAL_DIM, d_model, bias=False)
        self.reset_deterministic()

    def reset_deterministic(self) -> None:
        nn.init.zeros_(self.card_in.weight)
        nn.init.zeros_(self.global_pre.weight)
        nn.init.zeros_(self.global_post.weight)

    def forward(self, batch: Mapping[str, Tensor], out_dtype: torch.dtype) -> tuple[Tensor, Tensor]:
        """Compute ``(delta_tok (B, T, d), delta_post (B, d))`` in ``out_dtype``."""
        types = batch["types"]
        raw = batch["raw"]
        rel = batch["rel"]
        dest = batch["dest"]
        B, T = batch["tok_mask"].shape
        BT = B * T
        M = types.shape[0]
        dev = types.device

        # Spread-sink on CUDA avoids atomic contention on padding rows
        sink_b = 256 if dev.type == "cuda" else 1
        sink_bt = 256 if dev.type == "cuda" else 1
        row_id = torch.arange(M, device=dev, dtype=torch.long)
        sink_b_rows = B + (row_id & (sink_b - 1))
        sink_bt_rows = BT + (row_id & (sink_bt - 1))

        is_tok = dest < BT
        f_tok = torch.where(is_tok, dest // T, 0).clamp(0, max(B - 1, 0))
        # For kids (e.g. POWER), owner token is rel[:, 0]
        own_tok = rel[:, 0]
        own_is_tok = own_tok < BT
        f_kid = torch.where(own_is_tok, own_tok // T, 0).clamp(0, max(B - 1, 0))

        # 1. Per-sample combat flag, acting seat, and energy
        is_glob = is_tok & (types == int(Ent.GLOBAL))
        is_dec = is_tok & (types == int(Ent.DECISION))
        in_combat_b = torch.zeros(B + sink_b, device=dev, dtype=torch.int32).index_add(
            0, torch.where(is_glob, f_tok, sink_b_rows),
            torch.where(is_glob, raw[:, self._g_in_combat].to(torch.int32), 0),
        )[:B] > 0
        act_seat_b = torch.zeros(B + sink_b, device=dev, dtype=torch.int32).index_add(
            0, torch.where(is_dec, f_tok, sink_b_rows),
            torch.where(is_dec, raw[:, self._dec_acting_seat].to(torch.int32), 0),
        )[:B]

        is_seat = is_tok & (types == int(Ent.SEAT))
        is_act_seat = is_seat & (raw[:, self._s_seat].to(torch.int32) == act_seat_b[f_tok])
        energy_b = torch.zeros(B + sink_b, device=dev, dtype=torch.int32).index_add(
            0, torch.where(is_act_seat, f_tok, sink_b_rows),
            torch.where(is_act_seat, raw[:, self._s_energy].to(torch.int32).clamp(0, 99), 0),
        )[:B]

        # 2. Hermit powers: Concentration (all cards Dead On), Rugged (player), Bruise (enemy)
        is_pow = own_is_tok & (types == int(Ent.POWER))
        pid = raw[:, self._p_id].long()
        pamt = raw[:, self._p_amt].to(torch.int32).clamp(0, 999)
        if self._pid_conc >= 0:
            is_conc = is_pow & (pid == self._pid_conc) & (pamt > 0)
            has_conc_b = torch.zeros(B + sink_b, device=dev, dtype=torch.int32).index_add(
                0, torch.where(is_conc, f_kid, sink_b_rows), is_conc.to(torch.int32),
            )[:B] > 0
        else:
            has_conc_b = torch.zeros(B, device=dev, dtype=torch.bool)

        if self._pid_rugged >= 0:
            is_rug = is_pow & (pid == self._pid_rugged) & (pamt > 0)
            rugged_b = torch.zeros(B + sink_b, device=dev, dtype=torch.float32).index_add(
                0, torch.where(is_rug, f_kid, sink_b_rows),
                torch.where(is_rug, pamt.float(), 0.0),
            )[:B]
        else:
            rugged_b = torch.zeros(B, device=dev, dtype=torch.float32)

        if self._pid_bruise >= 0:
            is_bru = is_pow & (pid == self._pid_bruise) & (pamt > 0)
            bruise_b = torch.zeros(B + sink_b, device=dev, dtype=torch.float32).scatter_reduce(
                0, torch.where(is_bru, f_kid, sink_b_rows),
                torch.where(is_bru, pamt.float(), 0.0),
                reduce="amax", include_self=True,
            )[:B]
        else:
            bruise_b = torch.zeros(B, device=dev, dtype=torch.float32)

        # 3. Card masks & static Hermit flags
        is_card = is_tok & (types == int(Ent.CARD))
        cid = raw[:, self._c_id].long().clamp(0, self._n_cards - 1)
        cflags_lut = self._card_flags[cid]  # (M, 4) uint8
        is_do_card = is_card & (cflags_lut[:, 0] != 0)
        is_curse = is_card & (cflags_lut[:, 1] != 0)
        is_curse_syn = is_card & (cflags_lut[:, 2] != 0)
        is_bruise_card = is_card & (cflags_lut[:, 3] != 0)

        zone = raw[:, self._c_zone].to(torch.int32)
        own_seat = raw[:, self._c_seat].to(torch.int32) == act_seat_b[f_tok]
        in_combat_m = in_combat_b[f_tok]
        is_hand = is_card & in_combat_m & own_seat & (zone == int(Zone.HAND))
        is_deck_pile = is_card & own_seat & (
            (zone == int(Zone.HAND)) | (zone == int(Zone.DRAW))
            | (zone == int(Zone.DISCARD)) | (zone == int(Zone.DECK))
        )

        # Hand size & curse counts per sample
        hand_size_b = torch.zeros(B + sink_b, device=dev, dtype=torch.int32).index_add(
            0, torch.where(is_hand, f_tok, sink_b_rows), is_hand.to(torch.int32),
        )[:B]
        hand_curses_b = torch.zeros(B + sink_b, device=dev, dtype=torch.float32).index_add(
            0, torch.where(is_hand & is_curse, f_tok, sink_b_rows), (is_hand & is_curse).float(),
        )[:B]
        deck_curses_b = torch.zeros(B + sink_b, device=dev, dtype=torch.float32).index_add(
            0, torch.where(is_deck_pile & is_curse, f_tok, sink_b_rows), (is_deck_pile & is_curse).float(),
        )[:B]

        # 4. Exact Dead On geometry & 1-step alignment (O(M), zero O(H^2) matrix)
        H = hand_size_b[f_tok]
        pos = raw[:, self._c_pos].to(torch.int32).clamp(0, 32)
        energy_m = energy_b[f_tok]
        costs_x = (raw[:, self._c_cflags].to(torch.int32) & int(CostFlag.COSTS_X)) != 0
        raw_cost = raw[:, self._c_cost].to(torch.int32)
        # Unplayable cards often have negative cost (-1 / -2); mark them high cost (99) unless CostsX
        eff_cost = torch.where(costs_x, 0, torch.where(raw_cost < 0, 99, raw_cost))
        is_playable = is_hand & (eff_cost <= energy_m) & (~is_curse)

        # Signed distance from hand center: 2*pos - (H - 1). Center iff |offset| <= 1 (or Concentration / GLOW_GOLD).
        signed_off = 2 * pos - (H - 1)
        abs_dist = signed_off.abs()
        glow_gold = (raw[:, self._c_hflags].to(torch.int32) & int(HandFlag.GLOW_GOLD)) != 0
        conc_m = has_conc_b[f_tok]
        is_center_now = is_hand & ((abs_dist <= 1) | conc_m | (is_do_card & glow_gold))
        is_playable_do_now = is_playable & is_do_card & is_center_now

        # Off-center playable Dead On cards:
        #   - Right side (2*pos >= H + 1): playing any card at p_i < pos shifts it left -> closer;
        #     lands in EXACT center iff 2*pos == H + 1 (odd H, 1 slot right of center).
        #   - Left side (2*pos <= H - 3): playing any card at p_i > pos keeps its index while H shrinks -> closer;
        #     lands in EXACT center iff 2*pos == H - 3 (odd H, 1 slot left of center).
        is_off_do = is_playable & is_do_card & (~is_center_now) & (H >= 2)
        off_right = is_off_do & (signed_off >= 2)
        off_left = is_off_do & (signed_off <= -2)
        exact_right = off_right & (signed_off == 2)
        exact_left = off_left & (signed_off == -2)

        # Per-sample extrema of off-center Dead On targets (positions & minimum target energy cost)
        BIG = 999
        max_r_pos_b = torch.full((B + sink_b,), -1, device=dev, dtype=torch.int32).scatter_reduce(
            0, torch.where(off_right, f_tok, sink_b_rows),
            torch.where(off_right, pos, -1), reduce="amax", include_self=True,
        )[:B]
        min_r_cost_b = torch.full((B + sink_b,), BIG, device=dev, dtype=torch.int32).scatter_reduce(
            0, torch.where(off_right, f_tok, sink_b_rows),
            torch.where(off_right, eff_cost, BIG), reduce="amin", include_self=True,
        )[:B]
        min_l_pos_b = torch.full((B + sink_b,), BIG, device=dev, dtype=torch.int32).scatter_reduce(
            0, torch.where(off_left, f_tok, sink_b_rows),
            torch.where(off_left, pos, BIG), reduce="amin", include_self=True,
        )[:B]
        min_l_cost_b = torch.full((B + sink_b,), BIG, device=dev, dtype=torch.int32).scatter_reduce(
            0, torch.where(off_left, f_tok, sink_b_rows),
            torch.where(off_left, eff_cost, BIG), reduce="amin", include_self=True,
        )[:B]

        ex_r_pos_b = torch.full((B + sink_b,), -1, device=dev, dtype=torch.int32).scatter_reduce(
            0, torch.where(exact_right, f_tok, sink_b_rows),
            torch.where(exact_right, pos, -1), reduce="amax", include_self=True,
        )[:B]
        ex_r_cost_b = torch.full((B + sink_b,), BIG, device=dev, dtype=torch.int32).scatter_reduce(
            0, torch.where(exact_right, f_tok, sink_b_rows),
            torch.where(exact_right, eff_cost, BIG), reduce="amin", include_self=True,
        )[:B]
        ex_l_pos_b = torch.full((B + sink_b,), BIG, device=dev, dtype=torch.int32).scatter_reduce(
            0, torch.where(exact_left, f_tok, sink_b_rows),
            torch.where(exact_left, pos, BIG), reduce="amin", include_self=True,
        )[:B]
        ex_l_cost_b = torch.full((B + sink_b,), BIG, device=dev, dtype=torch.int32).scatter_reduce(
            0, torch.where(exact_left, f_tok, sink_b_rows),
            torch.where(exact_left, eff_cost, BIG), reduce="amin", include_self=True,
        )[:B]

        # Can playing card i (non-Dead-On, or any other playable card) align a Dead On card with enough energy left?
        rem_e = energy_m - eff_cost
        can_enabler = is_playable & (~is_do_card)
        enables_exact = can_enabler & (
            ((pos < ex_r_pos_b[f_tok]) & (rem_e >= ex_r_cost_b[f_tok]))
            | ((pos > ex_l_pos_b[f_tok]) & (rem_e >= ex_l_cost_b[f_tok]))
        )
        moves_closer = can_enabler & (
            ((pos < max_r_pos_b[f_tok]) & (rem_e >= min_r_cost_b[f_tok]))
            | ((pos > min_l_pos_b[f_tok]) & (rem_e >= min_l_cost_b[f_tok]))
        )

        # 5. Assemble 12-dim hand-card feature matrix (zero outside active combat hand)
        hand_f = is_hand.float()
        card_feats = torch.stack([
            is_do_card.float(),
            is_center_now.float(),
            (signed_off.float() * 0.125).clamp(-1.0, 1.0),
            (abs_dist.float() * 0.125).clamp(0.0, 1.0),
            is_playable_do_now.float(),
            is_off_do.float(),
            enables_exact.float(),
            moves_closer.float(),
            (H & 1).float(),
            is_curse.float(),
            is_curse_syn.float(),
            is_bruise_card.float(),
        ], dim=1) * hand_f.unsqueeze(-1)  # (M, 12)

        card_delta_m = self.card_in(card_feats.to(self.card_in.weight.dtype)).to(out_dtype)
        # Scatter per-card deltas into (BT, d)
        tok_dst = torch.where(is_hand, dest, sink_bt_rows)
        delta_tok_flat = torch.zeros((BT + sink_bt, self.d_model), device=dev, dtype=out_dtype).index_add(
            0, tok_dst, card_delta_m,
        )[:BT]

        # 6. Assemble 8-dim per-sample global features
        has_active_do_b = torch.zeros(B + sink_b, device=dev, dtype=torch.int32).index_add(
            0, torch.where(is_playable_do_now, f_tok, sink_b_rows), is_playable_do_now.to(torch.int32),
        )[:B] > 0
        has_off_do_b = torch.zeros(B + sink_b, device=dev, dtype=torch.int32).index_add(
            0, torch.where(is_off_do, f_tok, sink_b_rows), is_off_do.to(torch.int32),
        )[:B] > 0
        can_align_1step_b = torch.zeros(B + sink_b, device=dev, dtype=torch.int32).index_add(
            0, torch.where(enables_exact, f_tok, sink_b_rows), enables_exact.to(torch.int32),
        )[:B] > 0

        g_feats = torch.stack([
            has_active_do_b.float(),
            has_off_do_b.float(),
            can_align_1step_b.float(),
            has_conc_b.float(),
            (hand_curses_b * 0.25).clamp(0.0, 2.0),
            (deck_curses_b * 0.125).clamp(0.0, 2.0),
            (rugged_b * 0.25).clamp(0.0, 2.0),
            (bruise_b * 0.1).clamp(0.0, 3.0),
        ], dim=1) * in_combat_b.float().unsqueeze(-1)  # (B, 8)

        g_pre = self.global_pre(g_feats.to(self.global_pre.weight.dtype)).to(out_dtype)
        g_post = self.global_post(g_feats.to(self.global_post.weight.dtype)).to(out_dtype)

        # Add g_pre onto GLOBAL token (slot 0 of each sample)
        glob_idx = torch.arange(B, device=dev, dtype=torch.long) * T
        delta_tok_flat = delta_tok_flat.index_add(0, glob_idx, g_pre)

        return delta_tok_flat.view(B, T, self.d_model), g_post
