#!/usr/bin/env python3
"""Generate clean plain-Markdown evaluation reports from ``spire.habit_eval`` outputs.

Reads ``games.jsonl`` (and optional ``summary.json``, ``vocab.json``, ``catalog.json``) produced by
``python -m spire.habit_eval`` and renders GitHub-Flavored Markdown tables covering:

1. Overview: character, ascension, games, wins, winrate (+ Wilson 95% CI), mean/max floor,
   mean deck size, and Act 3 Boss A door reach.
2. Card Analysis (from ``games.jsonl``'s always-on ``card_reward_offers`` & ``act3_door_deck``):
   - Pick-vs-Skip Winrate Lift Top N (game-level disjoint pick vs skip sets)
   - Highest Pick Rate Top N (offer-level pick rate + held/deck rate)
   - Act 1 Workhorse Cards Top N (early high pick -> Act 3 drop)
   - Late-Game Scaling Cards Top N (Act 1 -> Act 3 pick-rate surge)
3. Relic & Ancient (遗物与古物) Choice Tables:
   - Act 1 / Act 2 / Act 3 Ancient Gift / Boss Relic 3-pick-1 Top tables
   - General Relic pick / held & winrate summary table
   - When reading stock ``spire.habit_eval`` output (which does not emit relic/ancient fields),
     clearly notes what stock ``habit_eval`` provides vs what extra logging is needed.

Optional ``--run`` mode wraps ``python -m spire.habit_eval ... --gamelog-games 0`` and immediately
formats the resulting ``games.jsonl`` into Markdown tables.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence


# =========================================================================== data structures


@dataclass(frozen=True)
class OverviewRow:
    character: str
    ascension: int | None
    games: int
    wins: int
    winrate: float
    ci_lo: float
    ci_hi: float
    mean_floor: float
    max_floor: int
    mean_deck_size: float | None
    act3_door_count: int
    act3_door_rate: float | None


@dataclass(frozen=True)
class ReportThresholds:
    """Sample-size thresholds scaled automatically with total games and winning decks."""
    min_picked_lift: int
    min_skipped_lift: int
    min_offered_pick: int
    min_act_offered: int
    min_offered_trap: int
    min_ancient_offered: int
    min_relic_held: int
    min_pair_cooccur: int


def compute_adaptive_thresholds(n_games: int, n_win_decks: int = 0) -> ReportThresholds:
    """Couple all table sample-size floors to the evaluation game count and winning-deck count."""
    n = max(1, int(n_games))
    w = max(0, int(n_win_decks))
    return ReportThresholds(
        min_picked_lift=max(5, round(n * 0.06)),
        min_skipped_lift=max(5, round(n * 0.06)),
        min_offered_pick=max(8, round(n * 0.10)),
        min_act_offered=max(3, round(n * 0.04)),
        min_offered_trap=max(10, round(n * 0.10)),
        min_ancient_offered=max(3, round(n * 0.02)),
        min_relic_held=max(5, round(n * 0.04)),
        min_pair_cooccur=max(3, round(w * 0.08)),
    )


@dataclass(frozen=True)
class CardLiftRow:
    card: str
    rarity: str
    pick_wr: float
    skip_wr: float
    lift_pp: float
    picked_games: int
    skipped_games: int
    picked_offers: int
    pick_rate: float = 0.0


@dataclass(frozen=True)
class CardPickRateRow:
    card: str
    rarity: str
    picked: int
    offered: int
    pick_rate: float
    held_rate: float | None


@dataclass(frozen=True)
class CardActShiftRow:
    card: str
    rarity: str
    act1_rate: float
    act2_rate: float | None
    act3_rate: float
    delta_pp: float
    act1_offers: int
    act3_offers: int


@dataclass(frozen=True)
class AncientChoiceRow:
    relic: str
    rarity: str
    picked: int
    offered: int
    pick_rate: float
    pick_wr: float | None
    skip_wr: float | None
    lift_pp: float | None


@dataclass(frozen=True)
class GeneralRelicRow:
    relic: str
    rarity: str
    picked: int
    offered: int
    pick_rate: float | None
    held_games: int
    held_rate: float
    held_wr: float | None
    lift_vs_base_pp: float | None = None


@dataclass(frozen=True)
class CardTrapRow:
    card: str
    rarity: str
    picked: int
    offered: int
    pick_rate: float
    pick_wr: float | None
    skip_wr: float | None


@dataclass(frozen=True)
class LossKillerRow:
    encounter: str
    act: int | None
    room: str
    deaths: int
    loss_share: float
    mean_floor: float


@dataclass(frozen=True)
class LossSummary:
    total_losses: int
    by_act: list[tuple[int, int, float]]
    by_room: list[tuple[str, int, float]]
    killers: list[LossKillerRow]


@dataclass(frozen=True)
class PlaystyleMetricRow:
    category: str
    metric: str
    value: str


@dataclass(frozen=True)
class DeckStapleRow:
    card: str
    rarity: str
    win_decks: int
    win_share: float
    loss_share: float | None


@dataclass(frozen=True)
class DeckSynergyRow:
    card_a: str
    card_b: str
    cooccur_games: int
    win_deck_share: float
    lift: float
    p_b_given_a: float
    p_a_given_b: float


# =========================================================================== helpers


def wilson_95(wins: int, n: int) -> tuple[float, float]:
    """Two-sided 95% Wilson score interval for ``wins`` out of ``n``."""
    if n <= 0:
        return 0.0, 1.0
    z = 1.959963984540054
    p = wins / n
    den = 1.0 + (z * z) / n
    mid = (p + (z * z) / (2.0 * n)) / den
    half = z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n) / den
    return max(0.0, mid - half), min(1.0, mid + half)


def _is_win(row: Mapping[str, Any]) -> bool:
    if "win" in row:
        return bool(row["win"])
    return str(row.get("result", "")).lower() == "win"


def _norm_name(name: Any) -> str:
    return str(name).split("+", 1)[0].strip().upper()


def _deck_size(row: Mapping[str, Any]) -> float | None:
    dc = row.get("deck_count_at_end")
    if isinstance(dc, list) and dc:
        vals = [float(x) for x in dc if x is not None]
        if vals:
            return sum(vals) / len(vals)
    if isinstance(dc, (int, float)):
        return float(dc)
    ds = row.get("act3_door_deck_size")
    if isinstance(ds, (int, float)):
        return float(ds)
    return None


def _extract_entries(cat_obj: Any) -> list[str]:
    if isinstance(cat_obj, list):
        return [str(x) for x in cat_obj]
    if isinstance(cat_obj, Mapping) and "entries" in cat_obj:
        return [str(x) for x in cat_obj["entries"]]
    return []


def load_rarities(
    vocab_path: Path | None,
    catalog_path: Path | None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Load ``(card_rarities, relic_rarities)`` mapping normalized uppercase vocab name -> rarity."""
    if vocab_path is None or catalog_path is None:
        return {}, {}
    if not vocab_path.is_file() or not catalog_path.is_file():
        return {}, {}
    vocab = json.loads(vocab_path.read_text(encoding="utf-8"))
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    v_cats = vocab.get("categories", {})
    c_cats = catalog.get("categories", {})

    card_entries = _extract_entries(v_cats.get("card"))
    card_rarities: dict[str, str] = {}
    for cid_str, levels in c_cats.get("card", {}).items():
        idx = int(cid_str)
        if 0 <= idx < len(card_entries):
            meta = levels[0] if isinstance(levels, list) and levels else levels
            if isinstance(meta, Mapping):
                rarity = meta.get("rarity")
                if rarity:
                    card_rarities[_norm_name(card_entries[idx])] = str(rarity)

    relic_entries = _extract_entries(v_cats.get("relic"))
    relic_rarities: dict[str, str] = {}
    for rid_str, meta in c_cats.get("relic", {}).items():
        idx = int(rid_str)
        if 0 <= idx < len(relic_entries) and isinstance(meta, Mapping):
            rarity = meta.get("rarity")
            if rarity:
                relic_rarities[_norm_name(relic_entries[idx])] = str(rarity)

    return card_rarities, relic_rarities


_ZH_RARITY: dict[str, str] = {
    "Common": "普通",
    "Uncommon": "罕见",
    "Rare": "稀有",
    "Basic": "基础",
    "Starter": "初始",
    "Ancient": "古物",
    "Event": "事件",
    "Shop": "商店",
    "Boss": "Boss",
    "Special": "特殊",
    "Curse": "诅咒",
    "Status": "状态",
    "Token": "衍生",
    "Quest": "任务",
}

_HELD_LABEL_ZH: dict[str, str] = {
    "Final Deck %": "终局牌组持有率",
    "Act 3 Door %": "三幕门持有率",
    "Drafted %": "抓取率",
}


def load_zh_names(path: Path | None) -> dict[str, dict[str, str]]:
    """Load optional ``zh_names.json`` mapping ``card`` / ``relic`` / ``character`` IDs to Chinese display names."""
    if path is None or not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, str]] = {}
    if isinstance(raw, Mapping):
        for cat in ("card", "relic", "character"):
            sub = raw.get(cat)
            if isinstance(sub, Mapping):
                out[cat] = {_norm_name(k): str(v) for k, v in sub.items() if v}
    return out


def _disp_name(
    raw_id: str,
    cat: str,
    zh_names: Mapping[str, Mapping[str, str]],
    lang: str,
) -> str:
    if lang != "zh":
        return raw_id
    if cat == "character":
        if raw_id == "ALL":
            return "合计"
        cmap = zh_names.get("character") or {}
        if "+" in raw_id:
            return "+".join(cmap.get(_norm_name(p), p) for p in raw_id.split("+"))
        return cmap.get(_norm_name(raw_id), raw_id)
    cmap = zh_names.get(cat) or {}
    return cmap.get(_norm_name(raw_id), raw_id)


def _disp_rarity(rarity: str, lang: str) -> str:
    if lang != "zh":
        return rarity
    return _ZH_RARITY.get(rarity, rarity)


def load_games_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


# =========================================================================== aggregations


def compute_overview(games: Sequence[Mapping[str, Any]]) -> list[OverviewRow]:
    groups: dict[tuple[str, int], list[Mapping[str, Any]]] = defaultdict(list)
    for g in games:
        char = str(g.get("lineup") or "UNKNOWN")
        asc = int(g.get("ascension", 0))
        groups[(char, asc)].append(g)

    def _summarize(char: str, asc: int | None, subset: Sequence[Mapping[str, Any]]) -> OverviewRow:
        n = len(subset)
        wins = sum(1 for r in subset if _is_win(r))
        wr = wins / n if n else 0.0
        lo, hi = wilson_95(wins, n)
        floors = [int(r.get("floor", 0)) for r in subset]
        mean_floor = sum(floors) / n if n else 0.0
        max_floor = max(floors) if floors else 0
        decks = [d for r in subset if (d := _deck_size(r)) is not None]
        mean_deck = (sum(decks) / len(decks)) if decks else None
        has_door = any("act3_door_reached" in r for r in subset)
        door_cnt = sum(1 for r in subset if bool(r.get("act3_door_reached")))
        door_rate = (door_cnt / n) if (n and has_door) else None
        return OverviewRow(
            character=char,
            ascension=asc,
            games=n,
            wins=wins,
            winrate=wr,
            ci_lo=lo,
            ci_hi=hi,
            mean_floor=mean_floor,
            max_floor=max_floor,
            mean_deck_size=mean_deck,
            act3_door_count=door_cnt,
            act3_door_rate=door_rate,
        )

    out = [_summarize(char, asc, groups[(char, asc)]) for char, asc in sorted(groups)]
    if len(out) > 1:
        out.append(_summarize("ALL", None, games))
    return out


def compute_card_lift(
    games: Sequence[Mapping[str, Any]],
    card_rarities: Mapping[str, str],
    *,
    min_picked: int = 5,
    min_skipped: int = 5,
    top_n: int | None = None,
) -> list[CardLiftRow]:
    """Compute game-level disjoint Pick-vs-Skip winrate lift for offered cards."""
    pick_games: dict[str, int] = defaultdict(int)
    pick_wins: dict[str, int] = defaultdict(int)
    skip_games: dict[str, int] = defaultdict(int)
    skip_wins: dict[str, int] = defaultdict(int)
    pick_offers: dict[str, int] = defaultdict(int)

    for g in games:
        win = _is_win(g)
        offered_in_game: set[str] = set()
        picked_in_game: set[str] = set()
        for off in g.get("card_reward_offers") or ():
            cards = [_norm_name(c) for c in (off.get("cards") or ()) if c]
            offered_in_game.update(cards)
            picked = off.get("picked")
            if picked:
                pnorm = _norm_name(picked)
                picked_in_game.add(pnorm)
                pick_offers[pnorm] += 1
        for card in offered_in_game:
            if card in picked_in_game:
                pick_games[card] += 1
                if win:
                    pick_wins[card] += 1
            else:
                skip_games[card] += 1
                if win:
                    skip_wins[card] += 1

    rows: list[CardLiftRow] = []
    for card in set(pick_games) | set(skip_games):
        pg = pick_games[card]
        sg = skip_games[card]
        if pg < min_picked or sg < min_skipped:
            continue
        p_wr = pick_wins[card] / pg
        s_wr = skip_wins[card] / sg
        rows.append(
            CardLiftRow(
                card=card,
                rarity=card_rarities.get(card, "—"),
                pick_wr=p_wr,
                skip_wr=s_wr,
                lift_pp=(p_wr - s_wr) * 100.0,
                picked_games=pg,
                skipped_games=sg,
                picked_offers=pick_offers[card],
                pick_rate=pg / (pg + sg),
            )
        )
    rows.sort(key=lambda r: (-r.lift_pp, -r.picked_games, r.card))
    return rows[:top_n] if top_n is not None else rows


def compute_card_pick_rates(
    games: Sequence[Mapping[str, Any]],
    card_rarities: Mapping[str, str],
    *,
    min_offered: int = 5,
    top_n: int | None = None,
) -> tuple[list[CardPickRateRow], str]:
    """Compute offer-level pick rates and game-level held/deck rates.

    Returns ``(rows, held_col_label)``.
    """
    offered: dict[str, int] = defaultdict(int)
    picked: dict[str, int] = defaultdict(int)
    drafted_games: dict[str, int] = defaultdict(int)

    has_final_deck = any(isinstance(g.get("final_deck"), list) for g in games)
    has_act3_deck = any(isinstance(g.get("act3_door_deck"), list) for g in games)
    held_games: dict[str, int] = defaultdict(int)
    held_denom = 0

    if has_final_deck:
        held_label = "Final Deck %"
        for g in games:
            dk = g.get("final_deck")
            if isinstance(dk, list):
                held_denom += 1
                for c in {_norm_name(x) for x in dk if x}:
                    held_games[c] += 1
    elif has_act3_deck:
        held_label = "Act 3 Door %"
        for g in games:
            dk = g.get("act3_door_deck")
            if isinstance(dk, list):
                held_denom += 1
                for c in {_norm_name(x) for x in dk if x}:
                    held_games[c] += 1
    else:
        held_label = "Drafted %"
        held_denom = len(games)

    for g in games:
        picked_this_game: set[str] = set()
        for off in g.get("card_reward_offers") or ():
            cards = [_norm_name(c) for c in (off.get("cards") or ()) if c]
            for c in cards:
                offered[c] += 1
            p = off.get("picked")
            if p:
                pnorm = _norm_name(p)
                picked[pnorm] += 1
                picked_this_game.add(pnorm)
        for c in picked_this_game:
            drafted_games[c] += 1

    rows: list[CardPickRateRow] = []
    for card, off_cnt in offered.items():
        if off_cnt < min_offered:
            continue
        p_cnt = picked[card]
        if has_final_deck or has_act3_deck:
            h_rate = (held_games[card] / held_denom) if held_denom > 0 else None
        else:
            h_rate = (drafted_games[card] / held_denom) if held_denom > 0 else None
        rows.append(
            CardPickRateRow(
                card=card,
                rarity=card_rarities.get(card, "—"),
                picked=p_cnt,
                offered=off_cnt,
                pick_rate=p_cnt / off_cnt,
                held_rate=h_rate,
            )
        )
    rows.sort(key=lambda r: (-r.pick_rate, -r.picked, r.card))
    return (rows[:top_n] if top_n is not None else rows), held_label


def compute_act_shift_cards(
    games: Sequence[Mapping[str, Any]],
    card_rarities: Mapping[str, str],
    *,
    min_act_offered: int = 3,
    top_n: int | None = None,
) -> tuple[list[CardActShiftRow], list[CardActShiftRow]]:
    """Compute (act1_workhorses, late_game_scalers) from per-act ``card_reward_offers``."""
    off_by_act: dict[tuple[str, int], int] = defaultdict(int)
    pick_by_act: dict[tuple[str, int], int] = defaultdict(int)
    cards_seen: set[str] = set()

    for g in games:
        for off in g.get("card_reward_offers") or ():
            act = int(off.get("act", 0))
            if act not in (1, 2, 3):
                continue
            for c in off.get("cards") or ():
                if c:
                    cn = _norm_name(c)
                    off_by_act[(cn, act)] += 1
                    cards_seen.add(cn)
            p = off.get("picked")
            if p:
                pick_by_act[(_norm_name(p), act)] += 1

    workhorses: list[CardActShiftRow] = []
    scalers: list[CardActShiftRow] = []

    for card in cards_seen:
        o1 = off_by_act[(card, 1)]
        o2 = off_by_act[(card, 2)]
        o3 = off_by_act[(card, 3)]
        if o1 < min_act_offered or o3 < min_act_offered:
            continue
        r1 = pick_by_act[(card, 1)] / o1
        r2 = (pick_by_act[(card, 2)] / o2) if o2 > 0 else None
        r3 = pick_by_act[(card, 3)] / o3
        delta_pp = (r3 - r1) * 100.0
        row = CardActShiftRow(
            card=card,
            rarity=card_rarities.get(card, "—"),
            act1_rate=r1,
            act2_rate=r2,
            act3_rate=r3,
            delta_pp=delta_pp,
            act1_offers=o1,
            act3_offers=o3,
        )
        if delta_pp < 0.0:
            workhorses.append(row)
        elif delta_pp > 0.0:
            scalers.append(row)

    workhorses.sort(key=lambda r: (r.delta_pp, -r.act1_rate, r.card))
    scalers.sort(key=lambda r: (-r.delta_pp, -r.act3_rate, r.card))
    if top_n is not None:
        workhorses = workhorses[:top_n]
        scalers = scalers[:top_n]
    return workhorses, scalers


_ANCIENT_SOURCES = frozenset({"ancient", "boss", "boss_relic", "ancient_gift", "event_relic"})


def _iter_ancient_choices(game: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return per-game Ancient / Boss relic choices without double-counting when both keys exist."""
    ac = game.get("ancient_choices")
    if isinstance(ac, list):
        return [item for item in ac if isinstance(item, Mapping)]
    rc = game.get("relic_choices")
    if isinstance(rc, list):
        return [
            item for item in rc
            if isinstance(item, Mapping) and str(item.get("source", "ancient")).lower() in _ANCIENT_SOURCES
        ]
    return []


def _iter_all_relic_choices(game: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return all per-game relic choices without double-counting when both keys exist."""
    rc = game.get("relic_choices")
    if isinstance(rc, list):
        return [item for item in rc if isinstance(item, Mapping)]
    ac = game.get("ancient_choices")
    if isinstance(ac, list):
        return [item for item in ac if isinstance(item, Mapping)]
    return []


def compute_ancient_choices_by_act(
    games: Sequence[Mapping[str, Any]],
    relic_rarities: Mapping[str, str],
    *,
    min_offered: int = 1,
    top_n: int | None = None,
) -> dict[int, list[AncientChoiceRow]]:
    """Compute Act 1 / Act 2 / Act 3 Ancient Gift / Boss Relic 3-pick-1 tables."""
    # per act -> relic -> counters
    offered: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    picked: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    pick_games: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    pick_wins: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    skip_games: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    skip_wins: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for g in games:
        win = _is_win(g)
        per_act_offered: dict[int, set[str]] = defaultdict(set)
        per_act_picked: dict[int, set[str]] = defaultdict(set)
        for ch in _iter_ancient_choices(g):
            act = int(ch.get("act", 0))
            if act not in (1, 2, 3):
                continue
            raw_offs = ch.get("offered") if ch.get("offered") is not None else ch.get("relics")
            offs = [_norm_name(r) for r in (raw_offs or ()) if r]
            for r in offs:
                offered[act][r] += 1
                per_act_offered[act].add(r)
            p = ch.get("picked")
            if p:
                pn = _norm_name(p)
                picked[act][pn] += 1
                per_act_picked[act].add(pn)
        for act, rset in per_act_offered.items():
            pset = per_act_picked[act]
            for r in rset:
                if r in pset:
                    pick_games[act][r] += 1
                    if win:
                        pick_wins[act][r] += 1
                else:
                    skip_games[act][r] += 1
                    if win:
                        skip_wins[act][r] += 1

    result: dict[int, list[AncientChoiceRow]] = {}
    for act in (1, 2, 3):
        rows: list[AncientChoiceRow] = []
        for relic, off_cnt in offered[act].items():
            if off_cnt < min_offered:
                continue
            p_cnt = picked[act][relic]
            pg = pick_games[act][relic]
            sg = skip_games[act][relic]
            p_wr = (pick_wins[act][relic] / pg) if pg > 0 else None
            s_wr = (skip_wins[act][relic] / sg) if sg > 0 else None
            lift = ((p_wr - s_wr) * 100.0) if (p_wr is not None and s_wr is not None) else None
            rows.append(
                AncientChoiceRow(
                    relic=relic,
                    rarity=relic_rarities.get(relic, "—"),
                    picked=p_cnt,
                    offered=off_cnt,
                    pick_rate=p_cnt / off_cnt,
                    pick_wr=p_wr,
                    skip_wr=s_wr,
                    lift_pp=lift,
                )
            )
        if rows:
            rows.sort(key=lambda r: (-r.pick_rate, -r.picked, r.relic))
            result[act] = rows[:top_n] if top_n is not None else rows
    return result


def compute_general_relics(
    games: Sequence[Mapping[str, Any]],
    relic_rarities: Mapping[str, str],
    *,
    min_held: int = 5,
    top_n: int | None = None,
) -> list[GeneralRelicRow]:
    """Compute general relic pick / held & winrate summary across all sources."""
    offered: dict[str, int] = defaultdict(int)
    picked: dict[str, int] = defaultdict(int)
    held_games: dict[str, int] = defaultdict(int)
    held_wins: dict[str, int] = defaultdict(int)
    n_games = len(games)

    for g in games:
        win = _is_win(g)
        for ch in _iter_all_relic_choices(g):
            raw_offs = ch.get("offered") if ch.get("offered") is not None else ch.get("relics")
            for r in raw_offs or ():
                if r:
                    offered[_norm_name(r)] += 1
            p = ch.get("picked")
            if p:
                picked[_norm_name(p)] += 1
        held_raw = g.get("relics_held") or g.get("final_relics")
        if isinstance(held_raw, list):
            for r in {_norm_name(x) for x in held_raw if x}:
                held_games[r] += 1
                if win:
                    held_wins[r] += 1

    all_relics = set(held_games)
    total_wins = sum(1 for g in games if _is_win(g))
    base_wr = (total_wins / n_games) if n_games > 0 else 0.0
    rows: list[GeneralRelicRow] = []
    for relic in all_relics:
        off_cnt = offered[relic]
        hg = held_games[relic]
        if hg < min_held:
            continue
        p_cnt = picked[relic]
        h_wr = (held_wins[relic] / hg) if hg > 0 else None
        rows.append(
            GeneralRelicRow(
                relic=relic,
                rarity=relic_rarities.get(relic, "—"),
                picked=p_cnt,
                offered=off_cnt,
                pick_rate=(p_cnt / off_cnt) if off_cnt > 0 else None,
                held_games=hg,
                held_rate=(hg / n_games) if n_games > 0 else 0.0,
                held_wr=h_wr,
                lift_vs_base_pp=((h_wr - base_wr) * 100.0) if h_wr is not None else None,
            )
        )
    # Sort by held_games descending (avoid sorting by raw held_wr which cherry-picks 100% rows).
    rows.sort(
        key=lambda r: (
            -r.held_games,
            -(r.pick_rate if r.pick_rate is not None else -1.0),
            -r.offered,
            r.relic,
        )
    )
    return rows[:top_n] if top_n is not None else rows


def compute_lowest_pick_cards(
    games: Sequence[Mapping[str, Any]],
    card_rarities: Mapping[str, str],
    *,
    min_offered: int = 20,
    top_n: int | None = 10,
) -> list[CardTrapRow]:
    """Compute lowest pick-rate cards (AI-avoided / trap cards) among frequently offered cards."""
    offered: dict[str, int] = defaultdict(int)
    picked: dict[str, int] = defaultdict(int)
    pick_g: dict[str, int] = defaultdict(int)
    pick_w: dict[str, int] = defaultdict(int)
    skip_g: dict[str, int] = defaultdict(int)
    skip_w: dict[str, int] = defaultdict(int)

    for g in games:
        offers = g.get("card_reward_offers")
        if not isinstance(offers, list):
            continue
        win = _is_win(g)
        seen_in_game: set[str] = set()
        picked_in_game: set[str] = set()
        for off in offers:
            if not isinstance(off, Mapping):
                continue
            cards = off.get("cards") or ()
            p = off.get("picked")
            p_norm = _norm_name(p) if p else None
            for c in cards:
                if not c:
                    continue
                cn = _norm_name(c)
                offered[cn] += 1
                seen_in_game.add(cn)
            if p_norm:
                picked[p_norm] += 1
                picked_in_game.add(p_norm)
        for cn in seen_in_game:
            if cn in picked_in_game:
                pick_g[cn] += 1
                if win:
                    pick_w[cn] += 1
            else:
                skip_g[cn] += 1
                if win:
                    skip_w[cn] += 1

    rows: list[CardTrapRow] = []
    for cn, off_cnt in offered.items():
        if off_cnt < min_offered:
            continue
        p_cnt = picked[cn]
        rows.append(
            CardTrapRow(
                card=cn,
                rarity=card_rarities.get(cn, "—"),
                picked=p_cnt,
                offered=off_cnt,
                pick_rate=p_cnt / off_cnt,
                pick_wr=(pick_w[cn] / pick_g[cn]) if pick_g[cn] > 0 else None,
                skip_wr=(skip_w[cn] / skip_g[cn]) if skip_g[cn] > 0 else None,
            )
        )
    rows.sort(key=lambda r: (r.pick_rate, -r.offered, r.card))
    return rows[:top_n] if top_n is not None else rows


def compute_loss_causes(
    games: Sequence[Mapping[str, Any]],
    *,
    top_n: int = 10,
) -> LossSummary | None:
    """Summarize defeat causes by Act, Room type, and killer enemy encounter."""
    losses = [g for g in games if not _is_win(g)]
    if not losses:
        return None
    n_loss = len(losses)
    act_cnt: dict[int, int] = defaultdict(int)
    room_cnt: dict[str, int] = defaultdict(int)
    killer_floors: dict[tuple[str, int | None, str], list[int]] = defaultdict(list)

    for g in losses:
        act_raw = g.get("act")
        act = int(act_raw) if act_raw is not None else None
        if act is not None:
            act_cnt[act] += 1
        room = str(g.get("room") or "Unknown")
        room_cnt[room] += 1
        enemies = g.get("enemies")
        if isinstance(enemies, list) and enemies:
            enc = " + ".join(str(x) for x in enemies if x)
        else:
            enc = room
        fl = int(g.get("floor") or 0)
        killer_floors[(enc, act, room)].append(fl)

    by_act = [(a, cnt, cnt / n_loss) for a, cnt in sorted(act_cnt.items())]
    by_room = [(r, cnt, cnt / n_loss) for r, cnt in sorted(room_cnt.items(), key=lambda x: (-x[1], x[0]))]
    killers = [
        LossKillerRow(
            encounter=enc,
            act=act,
            room=room,
            deaths=len(fls),
            loss_share=len(fls) / n_loss,
            mean_floor=sum(fls) / len(fls),
        )
        for (enc, act, room), fls in killer_floors.items()
    ]
    killers.sort(key=lambda r: (-r.deaths, r.mean_floor, r.encounter))
    return LossSummary(
        total_losses=n_loss,
        by_act=by_act,
        by_room=by_room,
        killers=killers[:top_n],
    )


def compute_playstyle_discipline(
    games: Sequence[Mapping[str, Any]],
    *,
    lang: str = "zh",
) -> list[PlaystyleMetricRow]:
    """Summarize route, campfire, shop removal, potion usage, and boss-entry HP discipline."""
    if not games:
        return []
    zh = lang == "zh"
    n = len(games)
    totals: dict[str, float] = defaultdict(float)
    has_counts = False
    boss_hp_by_act: dict[int, list[float]] = defaultdict(list)
    potions_end: list[int] = []

    for g in games:
        cnts = g.get("counts")
        if isinstance(cnts, Mapping) and cnts:
            has_counts = True
            for k, v in cnts.items():
                if isinstance(v, (int, float)):
                    totals[str(k)] += float(v)
        bhp = g.get("boss_start_team_hp")
        if isinstance(bhp, list):
            for idx, val in enumerate(bhp):
                if isinstance(val, (int, float)):
                    boss_hp_by_act[idx + 1].append(float(val))
        pe = g.get("potions_held_at_end")
        if isinstance(pe, (int, float)):
            potions_end.append(int(pe))

    if not has_counts and not boss_hp_by_act and not potions_end:
        return []

    rows: list[PlaystyleMetricRow] = []
    # Route & Elites
    for act in (1, 2, 3):
        entered = totals.get(f"elites_entered_act{act}", 0.0)
        ch_tot = totals.get(f"map_choice_elite_vs_other_act{act}", 0.0)
        ch_yes = totals.get(f"map_chose_elite_when_alternative_act{act}", 0.0)
        if entered > 0 or ch_tot > 0:
            appetite = f"（有替代路线时选精英 {_pct(ch_yes / ch_tot)}）" if (zh and ch_tot > 0) else (
                f" (elite appetite w/ alt: {_pct(ch_yes / ch_tot)})" if ch_tot > 0 else ""
            )
            rows.append(
                PlaystyleMetricRow(
                    category="路线 / 精英" if zh else "Route / Elites",
                    metric=f"第{act}幕场均精英" if zh else f"Act {act} Elites / Run",
                    value=f"{entered / n:.2f}{appetite}",
                )
            )

    # Campfire choices (exclude PROCEED which is just leaving the campfire after acting)
    rest_items = [
        (k.split(":", 1)[1], v)
        for k, v in totals.items()
        if k.startswith("rest:") and v > 0 and k.split(":", 1)[1].upper() != "PROCEED"
    ]
    rest_total = sum(v for _, v in rest_items)
    if rest_total > 0:
        rest_items.sort(key=lambda x: (-x[1], x[0]))
        parts_s = [
            f"{_disp_rest(name, lang)} {_pct(v / rest_total)} ({v / n:.2f}/局)"
            if zh
            else f"{name} {_pct(v / rest_total)} ({v / n:.2f}/run)"
            for name, v in rest_items[:4]
        ]
        rows.append(
            PlaystyleMetricRow(
                category="篝火策略" if zh else "Campfire",
                metric="选项分布" if zh else "Action Split",
                value=" · ".join(parts_s),
            )
        )

    # Shop & Card Removal
    shops = totals.get("shop_visits", 0.0)
    rem_aff = totals.get("removal_affordable_with_target", 0.0)
    rem_bought = totals.get("removal_bought", 0.0)
    if shops > 0 or rem_aff > 0:
        rem_str = (
            f"场均进店 {shops / n:.2f} 次；买得起且有目标时删牌率 {_pct(rem_bought / rem_aff)}（{int(rem_bought)}/{int(rem_aff)}）"
            if (zh and rem_aff > 0)
            else (
                f"{shops / n:.2f} shops/run; removal buy rate {_pct(rem_bought / rem_aff)} ({int(rem_bought)}/{int(rem_aff)})"
                if rem_aff > 0
                else (f"场均进店 {shops / n:.2f} 次" if zh else f"{shops / n:.2f} shops/run")
            )
        )
        rows.append(
            PlaystyleMetricRow(
                category="商店 / 删牌" if zh else "Shop / Removal",
                metric="进店与删牌率" if zh else "Visits & Removal",
                value=rem_str,
            )
        )

    # Potions
    pot_rooms = [(k.split(":", 1)[1], v) for k, v in totals.items() if k.startswith("potions_used:") and v > 0]
    if pot_rooms or potions_end:
        pot_rooms.sort(key=lambda x: (-x[1], x[0]))
        p_bits = [f"{_disp_room(rm, lang)} {v / n:.2f}" for rm, v in pot_rooms[:4]]
        if potions_end:
            mean_end = sum(potions_end) / len(potions_end)
            p_bits.append(f"终局剩余 {mean_end:.2f}" if zh else f"left at end {mean_end:.2f}")
        rows.append(
            PlaystyleMetricRow(
                category="药水纪律" if zh else "Potions",
                metric="场均使用 / 结余" if zh else "Used / Leftover",
                value=" · ".join(p_bits),
            )
        )

    # Boss-entry HP
    if boss_hp_by_act:
        hp_bits = [
            (f"第{a}幕 {_pct(sum(vals) / len(vals))}" if zh else f"Act {a} {_pct(sum(vals) / len(vals))}")
            for a, vals in sorted(boss_hp_by_act.items())
            if vals
        ]
        if hp_bits:
            rows.append(
                PlaystyleMetricRow(
                    category="血线控制" if zh else "HP Control",
                    metric="进 Boss 房平均血量" if zh else "Boss-Entry Mean HP",
                    value=" · ".join(hp_bits),
                )
            )
    return rows


def _is_basic_or_curse_card(card_norm: str, card_rarities: Mapping[str, str]) -> bool:
    rar = (card_rarities.get(card_norm) or "").strip().lower()
    if rar in ("basic", "curse", "status"):
        return True
    if card_norm.startswith(("STRIKE_", "DEFEND_", "ASCENDERS_BANE", "SLIMED", "WOUND", "BURN", "DAZED", "VOID")):
        return True
    return False


def compute_deck_structure(
    games: Sequence[Mapping[str, Any]],
    card_rarities: Mapping[str, str],
    *,
    min_cooccur: int = 5,
    max_staple_share: float = 0.75,
    min_lift: float = 1.15,
    top_n: int = 10,
) -> tuple[list[DeckStapleRow], list[DeckSynergyRow]]:
    """Split winning Act 3 door decks into (1) staple cards and (2) high-Lift non-staple synergy pairs."""
    win_decks: list[list[str]] = []
    loss_decks: list[list[str]] = []
    for g in games:
        deck = g.get("act3_door_deck")
        if not isinstance(deck, list) or not deck:
            continue
        uniq = sorted({_norm_name(c) for c in deck if c and not _is_basic_or_curse_card(_norm_name(c), card_rarities)})
        if not uniq:
            continue
        if _is_win(g):
            win_decks.append(uniq)
        else:
            loss_decks.append(uniq)

    if not win_decks:
        return [], []

    n_win = len(win_decks)
    n_loss = len(loss_decks)
    win_card_cnt: dict[str, int] = defaultdict(int)
    loss_card_cnt: dict[str, int] = defaultdict(int)
    for uniq in win_decks:
        for c in uniq:
            win_card_cnt[c] += 1
    for uniq in loss_decks:
        for c in uniq:
            loss_card_cnt[c] += 1

    staples = [
        DeckStapleRow(
            card=c,
            rarity=card_rarities.get(c, "—"),
            win_decks=cnt,
            win_share=cnt / n_win,
            loss_share=(loss_card_cnt[c] / n_loss) if n_loss > 0 else None,
        )
        for c, cnt in win_card_cnt.items()
    ]
    staples.sort(key=lambda r: (-r.win_decks, r.card))

    # Exclude ubiquitous staple cards (> max_staple_share) before computing synergy Lift.
    eligible_cards = {c for c, cnt in win_card_cnt.items() if (cnt / n_win) <= max_staple_share}
    pair_cnt: dict[tuple[str, str], int] = defaultdict(int)
    for uniq in win_decks:
        filt = [c for c in uniq if c in eligible_cards]
        for i in range(len(filt)):
            for j in range(i + 1, len(filt)):
                pair_cnt[(filt[i], filt[j])] += 1

    all_synergies: list[DeckSynergyRow] = []
    for (a, b), cnt in pair_cnt.items():
        if cnt < min_cooccur:
            continue
        p_a = win_card_cnt[a] / n_win
        p_b = win_card_cnt[b] / n_win
        p_ab = cnt / n_win
        lift = p_ab / (p_a * p_b) if (p_a > 0 and p_b > 0) else 0.0
        all_synergies.append(
            DeckSynergyRow(
                card_a=a,
                card_b=b,
                cooccur_games=cnt,
                win_deck_share=p_ab,
                lift=lift,
                p_b_given_a=cnt / win_card_cnt[a],
                p_a_given_b=cnt / win_card_cnt[b],
            )
        )

    strong = [r for r in all_synergies if r.lift >= min_lift]
    selected = strong if strong else [r for r in all_synergies if r.lift > 1.0]
    selected.sort(key=lambda r: (-r.lift, -r.cooccur_games, r.card_a, r.card_b))
    return staples[:top_n], selected[:top_n]


def _build_auto_profile(
    *,
    pick_rows: Sequence[CardPickRateRow],
    workhorses: Sequence[CardActShiftRow],
    scalers: Sequence[CardActShiftRow],
    traps: Sequence[CardTrapRow],
    loss_sum: LossSummary | None,
    disc_rows: Sequence[PlaystyleMetricRow],
    synergies: Sequence[DeckSynergyRow],
    z_map: Mapping[str, Mapping[str, str]],
    lang: str,
) -> list[str]:
    """Generate 4-6 concise, human-readable bullet points summarizing how the AI plays."""
    zh = lang == "zh"
    bullets: list[str] = []

    high_picks = [r for r in pick_rows if r.pick_rate >= 0.50][:3]
    if high_picks:
        top_picks = "、".join(
            f"**{_disp_name(r.card, 'card', z_map, lang)}**（{_pct(r.pick_rate, 0)}）"
            for r in high_picks
        ) if zh else ", ".join(
            f"**{_disp_name(r.card, 'card', z_map, lang)}** ({_pct(r.pick_rate, 0)})"
            for r in high_picks
        )
        bullets.append(
            f"- **核心必抓牌**：高频出现且抓取率最高的牌是 {top_picks}。"
            if zh else f"- **Core Auto-Picks**: Highest pick-rate staples are {top_picks}."
        )

    if workhorses or scalers:
        w_str = ("、".join(f"**{_disp_name(r.card, 'card', z_map, lang)}**（1幕 {_pct(r.act1_rate, 0)}→3幕 {_pct(r.act3_rate, 0)}）" for r in workhorses[:2])
                 if zh else ", ".join(f"**{_disp_name(r.card, 'card', z_map, lang)}** (A1 {_pct(r.act1_rate, 0)}→A3 {_pct(r.act3_rate, 0)})" for r in workhorses[:2]))
        s_str = ("、".join(f"**{_disp_name(r.card, 'card', z_map, lang)}**（1幕 {_pct(r.act1_rate, 0)}→3幕 {_pct(r.act3_rate, 0)}）" for r in scalers[:2])
                 if zh else ", ".join(f"**{_disp_name(r.card, 'card', z_map, lang)}** (A1 {_pct(r.act1_rate, 0)}→A3 {_pct(r.act3_rate, 0)})" for r in scalers[:2]))
        if w_str and s_str:
            bullets.append(
                f"- **抓牌节奏**：第1幕靠 {w_str} 打工过渡，后期转向补 {s_str}。"
                if zh else f"- **Draft Curve**: Act 1 leans on {w_str}, shifting late-game toward {s_str}."
            )

    true_traps = [r for r in traps if r.pick_rate <= 0.05][:3]
    if true_traps:
        t_str = ("、".join(f"**{_disp_name(r.card, 'card', z_map, lang)}**（{r.picked}/{r.offered}）" for r in true_traps)
                 if zh else ", ".join(f"**{_disp_name(r.card, 'card', z_map, lang)}** ({r.picked}/{r.offered})" for r in true_traps))
        bullets.append(
            f"- **AI 坚决避坑**：几乎从不抓取的高频牌为 {t_str}。"
            if zh else f"- **Avoided Traps**: Frequently offered cards almost never picked: {t_str}."
        )

    if synergies:
        top_syn = synergies[0]
        a_nm = _disp_name(top_syn.card_a, "card", z_map, lang)
        b_nm = _disp_name(top_syn.card_b, "card", z_map, lang)
        bullets.append(
            f"- **最强流派绑定**：剔除万金油后，协同度最高的组合是 **{a_nm} + {b_nm}**（协同度 {top_syn.lift:.2f}×，共现 {top_syn.cooccur_games} 局通关）。"
            if zh else f"- **Top Non-Staple Synergy**: **{a_nm} + {b_nm}** (Lift {top_syn.lift:.2f}x across {top_syn.cooccur_games} winning decks)."
        )

    camp = next((r.value for r in disc_rows if ("篝火" in r.category or "Campfire" in r.category)), None)
    shop = next((r.value for r in disc_rows if ("商店" in r.category or "Shop" in r.category)), None)
    if camp or shop:
        bits = [x for x in (camp, shop) if x]
        bullets.append(
            f"- **运营纪律**：{'；'.join(bits)}。"
            if zh else f"- **Macro Discipline**: {'; '.join(bits)}."
        )

    if loss_sum and loss_sum.killers:
        k0 = loss_sum.killers[0]
        enc_nm = _disp_encounter(k0.encounter, z_map, lang)
        bullets.append(
            f"- **最大绊脚石**：头号致死遭遇为 **{enc_nm}**（{k0.deaths} 局，占总败局 {_pct(k0.loss_share)}）。"
            if zh else f"- **Primary Killer**: **{enc_nm}** ({k0.deaths} losses, {_pct(k0.loss_share)} of defeats)."
        )

    return bullets


# =========================================================================== markdown rendering


_ROOM_ZH: dict[str, str] = {
    "Boss": "首领",
    "Elite": "精英",
    "Monster": "普通怪",
    "Event": "事件",
    "Shop": "商店",
    "RestSite": "篝火",
    "Treasure": "宝箱",
    "Map": "地图",
    "Unknown": "未知",
}

_REST_ZH: dict[str, str] = {
    "SMITH": "锻造升级",
    "HEAL": "休息回血",
    "RESTORE": "恢复",
    "DIG": "挖掘",
    "LIFT": "举重",
    "RECALL": "回忆",
    "TOKE": "删牌",
    "HATCH": "孵化",
    "MEND": "修补",
    "CLONE": "复制",
}


def _disp_room(room: str, lang: str) -> str:
    return _ROOM_ZH.get(room, room) if lang == "zh" else room


def _disp_rest(action: str, lang: str) -> str:
    return _REST_ZH.get(action.upper(), action) if lang == "zh" else action


def _disp_encounter(enc: str, z_map: Mapping[str, Mapping[str, str]], lang: str) -> str:
    if lang != "zh":
        return enc
    parts = [p.strip() for p in enc.split("+")]
    translated = []
    for p in parts:
        nm = _disp_name(p, "monster", z_map, lang)
        if nm == p and p in _ROOM_ZH:
            nm = _ROOM_ZH[p]
        translated.append(nm)
    return " + ".join(translated)


def _pct(val: float | None, decimals: int = 1) -> str:
    return f"{val * 100.0:.{decimals}f}%" if val is not None else "—"


def _pp(val: float | None, decimals: int = 1) -> str:
    return f"{val:+.{decimals}f} pp" if val is not None else "—"


def _md_table(headers: Sequence[str], alignments: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(alignments) + " |",
    ]
    for r in rows:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def render_markdown_report(
    games: Sequence[Mapping[str, Any]],
    *,
    summary: Mapping[str, Any] | None = None,
    card_rarities: Mapping[str, str] | None = None,
    relic_rarities: Mapping[str, str] | None = None,
    zh_names: Mapping[str, Mapping[str, str]] | None = None,
    lang: str = "zh",
    top_n: int = 15,
    act_top_n: int = 10,
    min_picked: int | None = None,
    min_skipped: int | None = None,
    min_offered: int | None = None,
    min_act_offered: int | None = None,
    title: str | None = None,
) -> str:
    """Render all evaluation tables as clean plain GitHub-Flavored Markdown with adaptive thresholds."""
    assert lang in ("zh", "en"), f"unsupported lang {lang!r}"
    zh = lang == "zh"
    c_rar = card_rarities or {}
    r_rar = relic_rarities or {}
    z_map = zh_names or {}
    resolved_title = title if title is not None else ("SpireNet 评估报告" if zh else "SpireNet Evaluation Report")

    n_win_decks = sum(1 for g in games if _is_win(g) and isinstance(g.get("act3_door_deck"), list) and g.get("act3_door_deck"))
    thr = compute_adaptive_thresholds(len(games), n_win_decks)
    eff_min_picked = thr.min_picked_lift if min_picked is None else min_picked
    eff_min_skipped = thr.min_skipped_lift if min_skipped is None else min_skipped
    eff_min_offered = thr.min_offered_pick if min_offered is None else min_offered
    eff_min_act = thr.min_act_offered if min_act_offered is None else min_act_offered
    eff_min_trap = thr.min_offered_trap if min_offered is None else max(min_offered, thr.min_offered_trap)

    # Precompute all sections so the top-level AI Playstyle Profile can summarize them cleanly.
    ov_rows = compute_overview(games)
    has_offers = any(bool(g.get("card_reward_offers")) for g in games)
    pick_rows, held_label = (
        compute_card_pick_rates(games, c_rar, min_offered=eff_min_offered, top_n=top_n)
        if has_offers else ([], "Act 3 Door %")
    )
    lift_rows = (
        compute_card_lift(games, c_rar, min_picked=eff_min_picked, min_skipped=eff_min_skipped, top_n=top_n)
        if has_offers else []
    )
    workhorses, scalers = (
        compute_act_shift_cards(games, c_rar, min_act_offered=eff_min_act, top_n=act_top_n)
        if has_offers else ([], [])
    )
    traps = (
        compute_lowest_pick_cards(games, c_rar, min_offered=eff_min_trap, top_n=act_top_n)
        if has_offers else []
    )
    ancient_by_act = compute_ancient_choices_by_act(games, r_rar, min_offered=thr.min_ancient_offered, top_n=act_top_n)
    gen_relics = compute_general_relics(games, r_rar, min_held=thr.min_relic_held, top_n=top_n)
    loss_sum = compute_loss_causes(games, top_n=act_top_n)
    disc_rows = compute_playstyle_discipline(games, lang=lang)
    staples, synergies = compute_deck_structure(
        games, c_rar, min_cooccur=thr.min_pair_cooccur, max_staple_share=0.75, min_lift=1.15, top_n=act_top_n
    )

    parts: list[str] = [f"# {resolved_title}"]

    if summary:
        info = summary.get("info") or {}
        meta_bits: list[str] = []
        if info.get("checkpoint"):
            lbl = "权重" if zh else "Checkpoint"
            meta_bits.append(f"{lbl}: `{Path(str(info['checkpoint'])).name}`")
        if summary.get("panel"):
            lbl = "测试集" if zh else "Panel"
            meta_bits.append(f"{lbl}: `{summary['panel']}`")
        if info.get("habit"):
            lbl = "习惯" if zh else "Habit"
            meta_bits.append(f"{lbl}: `{info['habit']}`")
        if info.get("mode"):
            lbl = "模式" if zh else "Mode"
            meta_bits.append(f"{lbl}: `{info['mode']}`")
        if summary.get("seconds") is not None:
            lbl = "耗时" if zh else "Elapsed"
            meta_bits.append(f"{lbl}: {float(summary['seconds']):.1f}s")
        if meta_bits:
            parts.append(" · ".join(meta_bits))

    # 1. Overview + Auto Playstyle Profile
    parts.append("## 1. 总体概览" if zh else "## 1. Overview")
    if ov_rows:
        ov_headers = (
            ["角色", "进阶", "局数", "胜场", "胜率", "95% 置信区间", "平均层数", "最高层数", "平均牌组", "三幕门到达"]
            if zh
            else ["Character", "Asc", "Games", "Wins", "Winrate", "95% CI", "Mean Floor", "Max Floor", "Mean Deck", "Act 3 Door"]
        )
        ov_table = _md_table(
            ov_headers,
            [":---", "---:", "---:", "---:", "---:", ":---:", "---:", "---:", "---:", "---:"],
            [
                [
                    _disp_name(r.character, "character", z_map, lang),
                    f"A{r.ascension}" if r.ascension is not None else "—",
                    str(r.games),
                    str(r.wins),
                    _pct(r.winrate),
                    f"[{r.ci_lo * 100:.1f}%, {r.ci_hi * 100:.1f}%]",
                    f"{r.mean_floor:.1f}",
                    str(r.max_floor),
                    f"{r.mean_deck_size:.1f}" if r.mean_deck_size is not None else "—",
                    f"{r.act3_door_count} ({_pct(r.act3_door_rate)})" if r.act3_door_rate is not None else "—",
                ]
                for r in ov_rows
            ],
        )
        parts.append(ov_table)
    else:
        parts.append("_未找到已完成对局。_" if zh else "_No completed games found._")

    profile_bullets = _build_auto_profile(
        pick_rows=pick_rows,
        workhorses=workhorses,
        scalers=scalers,
        traps=traps,
        loss_sum=loss_sum,
        disc_rows=disc_rows,
        synergies=synergies,
        z_map=z_map,
        lang=lang,
    )
    if profile_bullets:
        parts.append("### AI 打法画像（自动提炼）" if zh else "### AI Playstyle Profile (Auto-Summary)")
        parts.append("\n".join(profile_bullets))

    # 2. Card Analysis
    parts.append("## 2. 卡牌分析" if zh else "## 2. Card Analysis")
    if not has_offers:
        parts.append(
            "_`games.jsonl` 中未找到 `card_reward_offers` 记录。_"
            if zh
            else "_No `card_reward_offers` records found in `games.jsonl`._"
        )
    else:
        # 2a. Highest Pick Rate (Core auto-picks first)
        disp_held_label = _HELD_LABEL_ZH.get(held_label, held_label) if zh else held_label
        parts.append(
            f"### 2a. 核心必抓牌（最高选取率 Top {top_n}，最低出现={eff_min_offered}）"
            if zh
            else f"### 2a. Core Auto-Picks (Highest Pick Rate Top {top_n}, min offered={eff_min_offered})"
        )
        if pick_rows:
            pick_headers = (
                ["卡牌", "稀有度", "选取 / 出现", "选取率", disp_held_label]
                if zh
                else ["Card", "Rarity", "Picked / Offered", "Pick Rate", disp_held_label]
            )
            parts.append(
                _md_table(
                    pick_headers,
                    [":---", ":---", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.card, "card", z_map, lang),
                            _disp_rarity(r.rarity, lang),
                            f"{r.picked} / {r.offered}",
                            _pct(r.pick_rate),
                            _pct(r.held_rate),
                        ]
                        for r in pick_rows
                    ],
                )
            )
        else:
            parts.append(
                f"_没有卡牌满足阈值（`出现次数 >= {eff_min_offered}`）。_"
                if zh
                else f"_No cards met the threshold (`offered >= {eff_min_offered}`)._"
            )

        # 2b. Pick-vs-Skip Lift (with pick_rate context and adaptive floor)
        parts.append(
            f"### 2b. 选牌 vs 跳牌胜率差（Top {top_n}，最低选局={eff_min_picked}，最低跳局={eff_min_skipped}）"
            if zh
            else f"### 2b. Pick-vs-Skip Winrate Lift (Top {top_n}, min picked={eff_min_picked}, min skipped={eff_min_skipped})"
        )
        parts.append(
            "_提示：低选取率却高胜率差，常代表「卡组成型时锦上添花」而非无脑必抓，请结合选取率阅读。_"
            if zh
            else "_Note: Low pick rate with high winrate lift often indicates a situational/win-more pick rather than an unconditional staple._"
        )
        if lift_rows:
            lift_headers = (
                ["卡牌", "稀有度", "选取率", "选胜率", "跳胜率", "胜率差", "选局 / 跳局"]
                if zh
                else ["Card", "Rarity", "Pick %", "Pick WR", "Skip WR", "Lift (pp)", "Picked / Skipped"]
            )
            parts.append(
                _md_table(
                    lift_headers,
                    [":---", ":---", "---:", "---:", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.card, "card", z_map, lang),
                            _disp_rarity(r.rarity, lang),
                            _pct(r.pick_rate),
                            _pct(r.pick_wr),
                            _pct(r.skip_wr),
                            _pp(r.lift_pp),
                            f"{r.picked_games} / {r.skipped_games}",
                        ]
                        for r in lift_rows
                    ],
                )
            )
        else:
            parts.append(
                f"_没有卡牌满足阈值（`选局数 >= {eff_min_picked}` 且 `跳局数 >= {eff_min_skipped}`）。_"
                if zh
                else f"_No cards met the threshold (`picked_games >= {eff_min_picked}` and `skipped_games >= {eff_min_skipped}`)._"
            )

        # 2c. Act 1 Workhorse & 2d. Late-Game Scaling
        shift_headers = (
            ["卡牌", "稀有度", "第1幕", "第2幕", "第3幕", "差值 (3-1)", "1幕 / 3幕出现"]
            if zh
            else ["Card", "Rarity", "Act 1 %", "Act 2 %", "Act 3 %", "Delta (A3-A1)", "A1 / A3 Offers"]
        )
        parts.append(
            f"### 2c. 第1幕打工牌（前期高选 → 第3幕骤降，Top {act_top_n}，1/3幕最低出现={eff_min_act}）"
            if zh
            else f"### 2c. Act 1 Workhorse Cards (Early Pick -> Act 3 Drop, Top {act_top_n}, min A1 & A3 offers={eff_min_act})"
        )
        if workhorses:
            parts.append(
                _md_table(
                    shift_headers,
                    [":---", ":---", "---:", "---:", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.card, "card", z_map, lang),
                            _disp_rarity(r.rarity, lang),
                            _pct(r.act1_rate),
                            _pct(r.act2_rate),
                            _pct(r.act3_rate),
                            _pp(r.delta_pp),
                            f"{r.act1_offers} / {r.act3_offers}",
                        ]
                        for r in workhorses
                    ],
                )
            )
        else:
            parts.append(
                f"_没有卡牌满足第1幕 → 第3幕骤降条件（1/3幕出现次数 >= {eff_min_act}）。_"
                if zh
                else f"_No cards met the Act 1 -> Act 3 drop criteria (`A1 & A3 offers >= {eff_min_act}`)._"
            )

        parts.append(
            f"### 2d. 后期成长牌（第1幕 → 第3幕选取飙升，Top {act_top_n}，1/3幕最低出现={eff_min_act}）"
            if zh
            else f"### 2d. Late-Game Scaling Cards (Act 1 -> Act 3 Surge, Top {act_top_n}, min A1 & A3 offers={eff_min_act})"
        )
        if scalers:
            parts.append(
                _md_table(
                    shift_headers,
                    [":---", ":---", "---:", "---:", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.card, "card", z_map, lang),
                            _disp_rarity(r.rarity, lang),
                            _pct(r.act1_rate),
                            _pct(r.act2_rate),
                            _pct(r.act3_rate),
                            _pp(r.delta_pp),
                            f"{r.act1_offers} / {r.act3_offers}",
                        ]
                        for r in scalers
                    ],
                )
            )
        else:
            parts.append(
                f"_没有卡牌满足第1幕 → 第3幕飙升条件（1/3幕出现次数 >= {eff_min_act}）。_"
                if zh
                else f"_No cards met the Act 1 -> Act 3 surge criteria (`A1 & A3 offers >= {eff_min_act}`)._"
            )

        # 2e. Lowest Pick Rate (AI-avoided / trap cards)
        if traps:
            parts.append(
                f"### 2e. 最低选取率 / AI 眼中的陷阱牌（Top {act_top_n}，最低出现={eff_min_trap}）"
                if zh
                else f"### 2e. Lowest Pick Rate / AI-Avoided Cards (Top {act_top_n}, min offered={eff_min_trap})"
            )
            trap_headers = (
                ["卡牌", "稀有度", "选取 / 出现", "选取率", "选胜率", "跳胜率"]
                if zh
                else ["Card", "Rarity", "Picked / Offered", "Pick Rate", "Pick WR", "Skip WR"]
            )
            parts.append(
                _md_table(
                    trap_headers,
                    [":---", ":---", "---:", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.card, "card", z_map, lang),
                            _disp_rarity(r.rarity, lang),
                            f"{r.picked} / {r.offered}",
                            _pct(r.pick_rate),
                            _pct(r.pick_wr),
                            _pct(r.skip_wr),
                        ]
                        for r in traps
                    ],
                )
            )

    # 3. Relic & Ancient Choices
    parts.append("## 3. 遗物与古神赠礼" if zh else "## 3. Relic & Ancient Choices")
    if not ancient_by_act and not gen_relics:
        parts.append(
            "_当前 `games.jsonl` 未包含 `ancient_choices`、`relic_choices` 或 `relics_held` 字段，无法生成遗物与古神赠礼表。_"
            if zh
            else "_No `ancient_choices`, `relic_choices`, or `relics_held` records found in `games.jsonl`._"
        )
    else:
        anc_headers = (
            ["遗物 / 赠礼", "稀有度", "选取 / 出现", "选取率", "选胜率"]
            if zh
            else ["Relic / Gift", "Rarity", "Picked / Offered", "Pick Rate", "Pick WR"]
        )
        act_sub = {1: "3a", 2: "3b", 3: "3c"}
        for act in (1, 2, 3):
            rows = ancient_by_act.get(act)
            if not rows:
                continue
            sec = act_sub[act]
            parts.append(
                f"### {sec}. 第{act}幕古神赠礼 / Boss 遗物三选一（Top {act_top_n}，最低出现={thr.min_ancient_offered}）"
                if zh
                else f"### {sec}. Act {act} Ancient Gift / Boss Relic 3-Pick-1 (Top {act_top_n}, min offered={thr.min_ancient_offered})"
            )
            parts.append(
                _md_table(
                    anc_headers,
                    [":---", ":---", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.relic, "relic", z_map, lang),
                            _disp_rarity(r.rarity, lang),
                            f"{r.picked} / {r.offered}",
                            _pct(r.pick_rate),
                            _pct(r.pick_wr),
                        ]
                        for r in rows
                    ],
                )
            )

        if gen_relics:
            gen_headers = (
                ["遗物", "稀有度", "选取 / 出现", "选取率", "持有局数", "持有率", "持有胜率", "vs 基准"]
                if zh
                else ["Relic", "Rarity", "Picked / Offered", "Pick Rate", "Held Games", "Held %", "Held WR", "vs Base"]
            )
            parts.append(
                f"### 3d. 通用遗物选取 / 持有与胜率汇总（按持有局数 Top {top_n}，最低持有={thr.min_relic_held}）"
                if zh
                else f"### 3d. General Relic Pick / Held & Winrate Summary (Top {top_n} by Held Games, min held={thr.min_relic_held})"
            )
            parts.append(
                _md_table(
                    gen_headers,
                    [":---", ":---", "---:", "---:", "---:", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.relic, "relic", z_map, lang),
                            _disp_rarity(r.rarity, lang),
                            f"{r.picked} / {r.offered}" if r.offered > 0 else "—",
                            _pct(r.pick_rate),
                            str(r.held_games),
                            _pct(r.held_rate),
                            _pct(r.held_wr),
                            _pp(r.lift_vs_base_pp),
                        ]
                        for r in gen_relics
                    ],
                )
            )

    # 4. Loss Cause Anatomy (AI Killers)
    if loss_sum is not None:
        parts.append("## 4. 败局死因解剖（AI 杀手榜）" if zh else "## 4. Defeat Anatomy (Top AI Killers)")
        act_bits = [
            (f"第{a}幕 {cnt} 局 ({_pct(sh)})" if zh else f"Act {a}: {cnt} ({_pct(sh)})")
            for a, cnt, sh in loss_sum.by_act
        ]
        room_bits = [f"{_disp_room(rm, lang)} {cnt} ({_pct(sh)})" for rm, cnt, sh in loss_sum.by_room]
        summary_line = (
            f"总败局 {loss_sum.total_losses} 局"
            + (f" · 分幕分布：{' / '.join(act_bits)}" if act_bits else "")
            + (f" · 房间类型：{' / '.join(room_bits)}" if room_bits else "")
            if zh
            else f"Total losses: {loss_sum.total_losses}"
            + (f" · By Act: {' / '.join(act_bits)}" if act_bits else "")
            + (f" · By Room: {' / '.join(room_bits)}" if room_bits else "")
        )
        parts.append(summary_line)
        killer_headers = (
            ["致死遭遇", "幕数", "房间类型", "败局数", "占总败局", "平均阵亡层数"]
            if zh
            else ["Killer Encounter", "Act", "Room", "Deaths", "Share of Losses", "Mean Floor"]
        )
        parts.append(
            _md_table(
                killer_headers,
                [":---", ":---:", ":---", "---:", "---:", "---:"],
                [
                    [
                        _disp_encounter(k.encounter, z_map, lang),
                        (f"第{k.act}幕" if zh else f"Act {k.act}") if k.act is not None else "—",
                        _disp_room(k.room, lang),
                        str(k.deaths),
                        _pct(k.loss_share),
                        f"{k.mean_floor:.1f}",
                    ]
                    for k in loss_sum.killers
                ],
            )
        )

    # 5. Route, Campfire, Shop & Potion Discipline
    if disc_rows:
        parts.append("## 5. 路线、篝火、商店与药水纪律" if zh else "## 5. Route, Campfire, Shop & Potion Discipline")
        disc_headers = ["维度", "指标", "统计结果"] if zh else ["Category", "Metric", "Value"]
        parts.append(
            _md_table(
                disc_headers,
                [":---", ":---", ":---"],
                [[r.category, r.metric, r.value] for r in disc_rows],
            )
        )

    # 6. Winning Deck Structure (6a Staples + 6b High-Lift Non-Staple Synergies)
    if staples or synergies:
        parts.append("## 6. 通关牌组结构（万金油基石 & 流派协同）" if zh else "## 6. Winning Deck Structure (Staples & Archetype Synergies)")
        if staples:
            parts.append(
                f"### 6a. 通关牌组万金油基石（三幕门持有率 Top {act_top_n}）"
                if zh
                else f"### 6a. Winning Deck Staples (Act 3 Door Held Rate Top {act_top_n})"
            )
            st_headers = (
                ["卡牌", "稀有度", "通关持有局数", "通关持有率", "败局三幕门持有率"]
                if zh
                else ["Card", "Rarity", "Win Decks", "Win Deck %", "Loss Act 3 Deck %"]
            )
            parts.append(
                _md_table(
                    st_headers,
                    [":---", ":---", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.card, "card", z_map, lang),
                            _disp_rarity(r.rarity, lang),
                            str(r.win_decks),
                            _pct(r.win_share),
                            _pct(r.loss_share),
                        ]
                        for r in staples
                    ],
                )
            )
        if synergies:
            parts.append(
                f"### 6b. 高协同流派组合（剔除持有率 >75% 万金油，按协同度 Lift 排序，最低共现={thr.min_pair_cooccur}）"
                if zh
                else f"### 6b. High-Synergy Archetype Pairs (Excludes >75% Staples, Ranked by Lift, min co-occur={thr.min_pair_cooccur})"
            )
            parts.append(
                "_说明：协同度（Lift）= 实际共现概率 ÷ 两张牌独立出现预期概率；>1.0 说明两张牌倾向成对出现，数值越高流派绑定越强。_"
                if zh
                else "_Note: Lift = P(A∩B) / (P(A)·P(B)); values >1.0 indicate stronger-than-random archetype pairing._"
            )
            syn_headers = (
                ["卡牌 A", "卡牌 B", "协同度 (Lift)", "共现通关局数", "拿 A 时带 B", "拿 B 时带 A"]
                if zh
                else ["Card A", "Card B", "Lift", "Co-occur Wins", "P(B | A)", "P(A | B)"]
            )
            parts.append(
                _md_table(
                    syn_headers,
                    [":---", ":---", "---:", "---:", "---:", "---:"],
                    [
                        [
                            _disp_name(r.card_a, "card", z_map, lang),
                            _disp_name(r.card_b, "card", z_map, lang),
                            f"{r.lift:.2f}×",
                            str(r.cooccur_games),
                            _pct(r.p_b_given_a),
                            _pct(r.p_a_given_b),
                        ]
                        for r in synergies
                    ],
                )
            )

    return "\n\n".join(parts) + "\n"


# =========================================================================== CLI & --run wrapper


def build_habit_eval_command(
    *,
    python_exe: str,
    checkpoint: Path,
    host_config: Path,
    panel: Path,
    out_dir: Path,
    habit: str = "baseline",
    commit_select: str = "on",
    removal_rule: str = "off",
    envs: int = 4,
    device: str = "cuda",
    weights: str = "ema",
    no_graphs: bool = False,
    extra_args: Sequence[str] = (),
) -> list[str]:
    """Build ``python -B -m spire.habit_eval`` CLI args, always enforcing ``--gamelog-games 0``."""
    cmd = [
        python_exe,
        "-B",
        "-m",
        "spire.habit_eval",
        "--checkpoint",
        str(checkpoint),
        "--host-config",
        str(host_config),
        "--panel",
        str(panel),
        "--habit",
        habit,
        "--commit-select",
        commit_select,
        "--removal-rule",
        removal_rule,
        "--envs",
        str(envs),
        "--device",
        device,
        "--weights",
        weights,
        "--gamelog-games",
        "0",
        "--out",
        str(out_dir),
    ]
    if no_graphs:
        cmd.append("--no-graphs")
    cmd.extend(extra_args)
    return cmd


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Format spire.habit_eval outputs into clean plain Markdown tables.")
    ap.add_argument("--eval-dir", type=Path, default=None, help="Directory containing games.jsonl & summary.json (or --out for --run)")
    ap.add_argument("--games", type=Path, default=None, help="Explicit path to games.jsonl")
    ap.add_argument("--summary", type=Path, default=None, help="Optional path to summary.json")
    ap.add_argument("--vocab-dir", type=Path, default=None, help="Directory containing vocab.json & catalog.json for rarity lookup")
    ap.add_argument("--vocab", type=Path, default=None, help="Explicit path to vocab.json")
    ap.add_argument("--catalog", type=Path, default=None, help="Explicit path to catalog.json")
    ap.add_argument("--zh-names", type=Path, default=None, help="Optional path to zh_names.json for Simplified Chinese names")
    ap.add_argument("--lang", choices=("zh", "en"), default="zh", help="Report language (default: zh)")
    ap.add_argument("--out", type=Path, default=None, help="Write Markdown report to this file (default: stdout)")
    ap.add_argument("--title", default=None, help="Report title (default depends on --lang)")
    ap.add_argument("--top-n", type=int, default=15, help="Top N rows for card lift, pick rate, and general relic tables")
    ap.add_argument("--act-top-n", type=int, default=10, help="Top N rows for per-act shift and ancient relic tables")
    ap.add_argument("--min-picked", type=int, default=None, help="Min picked games for Pick-vs-Skip Lift table (default: auto-scaled by game count)")
    ap.add_argument("--min-skipped", type=int, default=None, help="Min skipped games for Pick-vs-Skip Lift table (default: auto-scaled by game count)")
    ap.add_argument("--min-offered", type=int, default=None, help="Min offered count for Highest Pick Rate table (default: auto-scaled by game count)")
    ap.add_argument("--min-act-offered", type=int, default=None, help="Min Act 1 and Act 3 offers for Act shift tables (default: auto-scaled by game count)")

    # Optional --run wrapper flags
    ap.add_argument("--run", action="store_true", help="Invoke python -m spire.habit_eval ... --gamelog-games 0 before formatting")
    ap.add_argument("--spirenet-py", type=Path, default=None, help="Path to spirenet/py directory for PYTHONPATH when using --run")
    ap.add_argument("--checkpoint", type=Path, default=None, help="Checkpoint .pt path (for --run)")
    ap.add_argument("--host-config", type=Path, default=None, help="Host config TOML path (for --run)")
    ap.add_argument("--panel", type=Path, default=None, help="Panel JSON path (for --run)")
    ap.add_argument("--habit", default="baseline", help="Habit spec for --run (default: baseline)")
    ap.add_argument("--commit-select", choices=("on", "off"), default="on", help="--commit-select for --run")
    ap.add_argument("--removal-rule", default="off", help="--removal-rule for --run")
    ap.add_argument("--envs", type=int, default=4, help="Parallel host envs for --run (default: 4)")
    ap.add_argument("--device", default="cuda", help="Device for --run (default: cuda)")
    ap.add_argument("--weights", choices=("ema", "online"), default="ema", help="Checkpoint weights for --run")
    ap.add_argument("--no-graphs", action="store_true", help="Pass --no-graphs to habit_eval")
    ap.add_argument("--extra-arg", action="append", default=[], help="Extra argument forwarded to spire.habit_eval (repeatable)")

    args = ap.parse_args(argv)

    if args.run:
        if not (args.checkpoint and args.host_config and args.panel and args.eval_dir):
            ap.error("--run requires --checkpoint, --host-config, --panel, and --eval-dir")
        cmd = build_habit_eval_command(
            python_exe=sys.executable,
            checkpoint=args.checkpoint,
            host_config=args.host_config,
            panel=args.panel,
            out_dir=args.eval_dir,
            habit=args.habit,
            commit_select=args.commit_select,
            removal_rule=args.removal_rule,
            envs=args.envs,
            device=args.device,
            weights=args.weights,
            no_graphs=args.no_graphs,
            extra_args=args.extra_arg,
        )
        env = os.environ.copy()
        if args.spirenet_py is not None:
            prev = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = str(args.spirenet_py) + (os.pathsep + prev if prev else "")
        subprocess.run(cmd, check=True, env=env)

    games_path = args.games or (args.eval_dir / "games.jsonl" if args.eval_dir else None)
    if games_path is None or not games_path.is_file():
        ap.error("Provide --eval-dir <dir> or --games <games.jsonl>")

    summary_path = args.summary or (args.eval_dir / "summary.json" if args.eval_dir else None)
    summary = (
        json.loads(summary_path.read_text(encoding="utf-8"))
        if summary_path is not None and summary_path.is_file()
        else None
    )

    vocab_path = args.vocab or (args.vocab_dir / "vocab.json" if args.vocab_dir else None)
    catalog_path = args.catalog or (args.vocab_dir / "catalog.json" if args.vocab_dir else None)
    zh_names_path = args.zh_names or (args.vocab_dir / "zh_names.json" if args.vocab_dir else None)
    card_rarities, relic_rarities = load_rarities(vocab_path, catalog_path)
    zh_names = load_zh_names(zh_names_path)

    games = load_games_jsonl(games_path)
    md = render_markdown_report(
        games,
        summary=summary,
        card_rarities=card_rarities,
        relic_rarities=relic_rarities,
        zh_names=zh_names,
        lang=args.lang,
        top_n=args.top_n,
        act_top_n=args.act_top_n,
        min_picked=args.min_picked,
        min_skipped=args.min_skipped,
        min_offered=args.min_offered,
        min_act_offered=args.min_act_offered,
        title=args.title,
    )

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(md, encoding="utf-8")
    else:
        sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
