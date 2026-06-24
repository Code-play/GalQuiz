# -*- coding: utf-8 -*-
"""IPF (Iterative Proportional Fitting) question allocation."""

import json
import os
from typing import Dict, List, Optional, Tuple, Any

from ._state import _games_file, _allocation_file
from .config import load_config


def allocate_questions(
    config: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
) -> Tuple[int, List[str]]:
    """IPF（迭代比例拟合）题目分配。

    从 all_qualifying_games.json 读取游戏热度，按 pipeline_config.json
    的 allocation 段参数分配题目数，保存到 allocation.json。

    Args:
        config: pipeline config dict (None = auto-load)
        dry_run: 不写文件，仅返回结果

    Returns:
        (allocated_game_count, log_lines)
    """
    if config is None:
        config = load_config()

    alloc_cfg = config.get("allocation", {})
    total_target = alloc_cfg.get("total_target", 1500)
    max_per = alloc_cfg.get("max_questions", 15)
    alpha = alloc_cfg.get("alpha", 1.5)
    min_q = alloc_cfg.get("min_questions", 2)

    log: List[str] = []

    games_path = _games_file()
    if not os.path.exists(games_path):
        log.append(f"ERROR: Games file not found: {games_path}")
        log.append("Run 'python -m quiz_app.cli filter' first.")
        return 0, log

    with open(games_path, "r", encoding="utf-8") as f:
        games = json.load(f)

    n = len(games)
    if n == 0:
        log.append("ERROR: No games to allocate.")
        return 0, log

    # Auto-raise Q if needed
    needed = n * min_q
    actual_q = total_target
    if total_target <= needed:
        actual_q = needed + max(500, n)
        log.append(
            f"[Auto-raise] Q: {total_target} -> {actual_q} "
            f"({n} games × {min_q} min = {needed})"
        )

    # IPF allocation
    items = []
    for g in games:
        name = g.get("name_cn") or g.get("name", "")
        hot = g.get("heat", 0)
        if hot < 0:
            hot = 0
        items.append({"name": name, "hot": hot})

    # Power transform
    for it in items:
        it["adj_hot"] = it["hot"] ** alpha if it["hot"] > 0 else 0

    total_adj = sum(it["adj_hot"] for it in items)

    locked = [False] * n
    questions = [min_q] * n
    remaining_for_ipf = actual_q - n * min_q

    if total_adj > 0 and remaining_for_ipf > 0:
        for _ in range(20):
            locked_sum = sum(
                questions[i] - min_q for i in range(n) if locked[i]
            )
            remaining = remaining_for_ipf - locked_sum
            unlocked_sum = sum(
                items[i]["adj_hot"] for i in range(n) if not locked[i]
            )
            if unlocked_sum <= 0 or remaining <= 0:
                break

            new_locks = 0
            for i in range(n):
                if locked[i]:
                    continue
                extra = int(items[i]["adj_hot"] / unlocked_sum * remaining)
                if questions[i] + extra >= max_per:
                    questions[i] = max_per
                    locked[i] = True
                    new_locks += 1
                else:
                    questions[i] = min_q + extra

            if new_locks == 0:
                break

        # Fill remainder
        remainder = actual_q - sum(questions)
        if remainder > 0:
            candidates = sorted(
                [i for i in range(n) if questions[i] < max_per],
                key=lambda i: items[i]["adj_hot"],
                reverse=True,
            )
            while remainder > 0 and candidates:
                next_round = []
                for i in candidates:
                    if remainder <= 0:
                        break
                    if questions[i] < max_per:
                        questions[i] += 1
                        remainder -= 1
                        if questions[i] < max_per:
                            next_round.append(i)
                candidates = next_round

    # Build output (sorted by questions desc)
    alloc_list = []
    for i, it in enumerate(items):
        alloc_list.append({
            "name": it["name"],
            "hot": it["hot"],
            "questions": questions[i],
        })
    alloc_list.sort(key=lambda x: x["questions"], reverse=True)

    total_alloc = sum(a["questions"] for a in alloc_list)

    # Stats
    dist: Dict[int, int] = {}
    for a in alloc_list:
        nq = a["questions"]
        dist[nq] = dist.get(nq, 0) + 1

    log.append(
        f"Games: {n}  Target: {total_target}  Actual: {total_alloc}  "
        f"Max: {max_per}  Min: {min_q}  Alpha: {alpha}"
    )
    log.append(f"Distribution: {dict(sorted(dist.items()))}")

    top5 = alloc_list[:5]
    bottom5 = alloc_list[-5:]
    log.append(
        f"Top: " + " | ".join(f"{a['name'][:20]} {a['questions']}q" for a in top5)
    )
    log.append(
        f"Bottom: " + " | ".join(f"{a['name'][:20]} {a['questions']}q" for a in bottom5)
    )

    if not dry_run:
        out_path = _allocation_file()
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(alloc_list, f, ensure_ascii=False, indent=2)
        log.append(f"Saved to {out_path}")
    else:
        log.append("[DRY RUN] Would save allocation.json")

    return len(alloc_list), log
