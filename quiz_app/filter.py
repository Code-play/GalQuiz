# -*- coding: utf-8 -*-
"""Filter qualifying games from Bangumi dump."""

import json
import math
import os
from typing import Dict, List, Optional, Tuple, Any

from ._state import _games_file
from .config import load_config


def filter_games(
    config: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
) -> Tuple[int, List[str]]:
    """从 Bangumi dump 筛选合格游戏，生成 all_qualifying_games.json。

    参数从 pipeline_config.json 的 filter 段读取，支持微调。
    Returns:
        (game_count, log_lines)
    """
    if config is None:
        config = load_config()

    filter_cfg = config.get("filter", {})

    subject_path = filter_cfg.get(
        "subject_path", "./bgm_dump/subject.jsonlines",
    )
    subject_type = filter_cfg.get("type", 4)
    required_tags = [t.lower() for t in filter_cfg.get("required_tags", ["galgame"])]
    adv_avg_vn_tags = [t.lower() for t in filter_cfg.get("adv_avg_vn_tags", ["adv", "avg", "vn"])]
    min_votes = filter_cfg.get("min_votes", 400)
    top_n = filter_cfg.get("top_n", 400)
    sort_by = filter_cfg.get("sort_by", "heat")

    hp = filter_cfg.get("heat_params", {})
    max_votes = hp.get("max_votes", 15000)
    max_fav = hp.get("max_fav", 20000)
    pop_fav_weight = hp.get("pop_fav_weight", 0.6)
    pop_vote_weight = hp.get("pop_vote_weight", 0.4)
    bonus_multiplier = hp.get("bonus_multiplier", 0.5)
    bonus_threshold = hp.get("bonus_threshold", 8.0)
    rank_boost_multiplier = hp.get("rank_boost_multiplier", 0.15)
    rank_boost_threshold = hp.get("rank_boost_threshold", 10000)

    log: List[str] = []

    if not os.path.exists(subject_path):
        log.append(f"ERROR: subject_path not found: {subject_path}")
        return 0, log

    log.append(f"Scanning: {subject_path}")
    log.append(
        f"Filters: type={subject_type}, tags={' & '.join(required_tags)}"
        f" & ({' | '.join(adv_avg_vn_tags)}), min_votes={min_votes}"
    )
    log.append(f"Sort: {sort_by}, Top N: {top_n}")

    adv_avg_set = set(adv_avg_vn_tags)

    qualifying: List[dict] = []
    total_lines = 0
    total_games = 0

    with open(subject_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            total_lines += 1
            if total_lines % 200000 == 0:
                log.append(
                    f"  Scanned {total_lines} lines, "
                    f"found {len(qualifying)} qualifying..."
                )
            try:
                data = json.loads(line)
            except Exception:
                continue

            if data.get("type") != subject_type:
                continue
            total_games += 1

            tags = [t["name"].strip().lower() for t in data.get("tags", [])]
            meta_tag_names = [
                str(t).strip().lower() for t in (data.get("meta_tags") or [])
            ]
            all_tags = set(tags + meta_tag_names)

            # Tag filter: must have all required_tags + at least one adv_avg_vn tag
            if not all(r in all_tags for r in required_tags):
                continue
            if not (all_tags & adv_avg_set):
                continue

            score_details = data.get("score_details", {})
            total_votes = sum(int(v) for v in score_details.values())
            if total_votes < min_votes:
                continue

            fav = data.get("favorite", {})
            fav_total = sum(int(v) for v in fav.values())

            qualifying.append({
                "id": data["id"],
                "name": data.get("name", ""),
                "name_cn": data.get("name_cn", ""),
                "score": data.get("score", 0) or 0,
                "total_votes": total_votes,
                "fav_total": fav_total,
                "rank": data.get("rank", 0) or 0,
                "date": data.get("date", ""),
                "tags": [t["name"] for t in data.get("tags", [])],
                "summary": (data.get("summary") or "")[:200],
                "platform": data.get("platform", 0),
            })

    log.append(
        f"Scanned {total_lines} lines, {total_games} games (type={subject_type}), "
        f"{len(qualifying)} passed hard filters"
    )

    # Dedup by name_cn (fallback to name)
    seen: set = set()
    deduped: List[dict] = []
    skipped_dup = 0
    for g in qualifying:
        cn = (g.get("name_cn") or "").strip()
        if not cn:
            cn = g.get("name", "").strip()
        if not cn:
            skipped_dup += 1
            continue
        key = cn.lower()
        if key in seen:
            skipped_dup += 1
            continue
        seen.add(key)
        deduped.append(g)

    log.append(f"Dedup: kept {len(deduped)}, skipped {skipped_dup}")

    # Exclusion by name
    exclude_names = filter_cfg.get("exclude_names", [])
    if exclude_names:
        before_excl = len(deduped)
        deduped = [
            g for g in deduped if not any(
                excl.lower() in (g.get("name_cn") or "").lower()
                or excl.lower() in (g.get("name") or "").lower()
                for excl in exclude_names
            )
        ]
        log.append(f"Excluded by name: {before_excl - len(deduped)} games")

    # Compute heat for ALL qualified games
    for g in deduped:
        v = g["total_votes"]
        f = g["fav_total"]
        R = g["score"]
        rk = g.get("rank", 0) or 0
        bonus = bonus_multiplier * max(0, R - bonus_threshold)
        vote_factor = math.sqrt(min(v, max_votes) / max_votes) if v > 0 else 0
        fav_factor = math.sqrt(min(f, max_fav) / max_fav) if f > 0 else 0
        popularity = pop_fav_weight * fav_factor + pop_vote_weight * vote_factor
        if rk > 0 and rk < rank_boost_threshold:
            rank_boost = 1.0 + rank_boost_multiplier * math.log10(
                rank_boost_threshold / rk
            )
        else:
            rank_boost = 1.0
        g["heat"] = round((R + bonus) * popularity * rank_boost, 6)
        g["engagement"] = v + f

        # Nukige penalty
        np_cfg = hp.get("nukige_penalty", {})
        if np_cfg.get("enabled", False):
            game_tags = set(t.lower() for t in g.get("tags", []))
            if "拔作" in game_tags:
                sc = g["score"]
                vt = g["total_votes"]
                quality_set = set(
                    t.lower() for t in np_cfg.get("quality_tags", [])
                )
                protected = (
                    sc >= np_cfg.get("score_threshold", 7.5)
                    or vt >= np_cfg.get("votes_threshold", 2500)
                    or bool(game_tags & quality_set)
                )
                if not protected:
                    penalty = np_cfg.get("penalty_factor", 0.75)
                    g["heat"] = round(g["heat"] * penalty, 6)
                    g["_nukige_penalized"] = True

    # Sort
    if sort_by == "heat":
        deduped.sort(key=lambda x: (x["heat"], x["engagement"]), reverse=True)
    else:
        def _rank_sort_key(g):
            r = g["rank"]
            return (0, r) if r > 0 else (1, 99999)
        deduped.sort(key=_rank_sort_key)

    # Take top_n
    top = deduped[:top_n]
    ranked_count = sum(1 for g in top if g["rank"] > 0)
    unranked_count = sum(1 for g in top if g["rank"] == 0)

    log.append(
        f"Top {top_n}: {ranked_count} ranked + {unranked_count} unranked"
    )

    # Assign computed_rank
    for i, g in enumerate(top):
        g["computed_rank"] = i + 1

    if top_n < len(deduped):
        cutoff = deduped[top_n - 1]
        first_out = deduped[top_n]
        log.append(
            f"Cutoff: #{top_n} {cutoff.get('name_cn') or cutoff['name']} "
            f"(heat={cutoff['heat']:.4f})"
        )
        log.append(
            f"First out: {first_out.get('name_cn') or first_out['name']} "
            f"(heat={first_out['heat']:.4f})"
        )

    if not dry_run:
        out_path = _games_file()
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(top, f, ensure_ascii=False, indent=2)
        log.append(f"Saved {len(top)} games to {out_path}")
    else:
        log.append(f"[DRY RUN] Would save {len(top)} games")

    return len(top), log
