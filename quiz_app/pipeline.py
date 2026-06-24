# -*- coding: utf-8 -*-
"""Producer-consumer pipeline: build → generate."""

import json
import os
import queue
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from typing import Dict, List, Optional, Tuple, Any

from ._state import _games_file, _work_dir, _SENTINEL, get_work_dir
from .config import load_config
from .db import init_db
from .build import _build_single_game
from .generate import generate_questions


def pipeline_build_generate(
    config: Optional[Dict[str, Any]] = None,
    game: Optional[str] = None,
    limit: Optional[int] = None,
) -> Tuple[int, List[str]]:
    """流水线模式：边构建索引边生成题目。

    生产-消费架构：
    - Crawler pool：从游戏工作队列取任务 → 5源并行抓取 → 写入 FTS5
      → 推入 task_queue 触发下游
    - Generator pool：从 task_queue 取已构建的游戏 → 调用 DeepSeek 出题
    - 两层线程池仅通过 queue.Queue 通信，完全解耦。

    Returns:
        (generated_count, log_lines)
    """
    from .sources import list_enabled

    if config is None:
        config = load_config()

    plugins = list_enabled(config)
    pipeline_cfg = config.get("pipeline", {})
    max_workers = pipeline_cfg.get("max_workers", 8)
    crawl_workers = pipeline_cfg.get("crawl_workers", 4)
    gen_workers = max_workers

    # ── Resolve game list ──────────────────────────────────
    games_file = _games_file()
    if not os.path.exists(games_file):
        return 0, [f"ERROR: {games_file} not found"]

    with open(games_file, "r", encoding="utf-8") as f:
        all_games = json.load(f)

    log: List[str] = []

    if game:
        def _rank_priority(g):
            r = g.get("rank") or 0
            return -1 if r == 0 else (10000 - r)
        all_games.sort(key=_rank_priority, reverse=True)
        id_map: Dict[str, Tuple[str, str, str]] = {}
        id_orig: Dict[str, str] = {}
        for g in all_games:
            cn = g.get("name_cn", "")
            nm = g.get("name", "")
            if cn:
                id_map[cn] = (str(g["id"]), cn, nm)
            if nm and nm != cn:
                id_map[nm] = (str(g["id"]), cn or nm, nm)
            if nm:
                id_orig[str(g["id"])] = nm
        seen: set = set()
        game_list: List[Tuple[str, str, str]] = []
        for gn in [x.strip() for x in game.split(",") if x.strip()]:
            if gn in id_map:
                gid, dname, gorig = id_map[gn]
                orig = id_orig.get(str(gid), gorig)
                if gid not in seen:
                    game_list.append((gid, dname, orig))
                    seen.add(gid)
            else:
                log.append(f"ERROR: '{gn}' not found")
                return 0, log
    else:
        def _rank_priority(g):
            r = g.get("rank") or 0
            return -1 if r == 0 else (10000 - r)
        all_games.sort(key=_rank_priority, reverse=True)
        seen_cn: set = set()
        game_list = []
        for g in all_games:
            cn = g.get("name_cn") or g.get("name", "")
            if not cn:
                continue
            if cn in seen_cn:
                continue
            seen_cn.add(cn)
            game_list.append((str(g["id"]), cn, g.get("name", "")))
        if limit:
            game_list = game_list[:limit]

    # Ensure tables exist
    init_db().close()

    n_games = len(game_list)
    log.append(
        f"Pipeline: {n_games} games, {len(plugins)} sources, "
        f"{crawl_workers} crawlers → queue({crawl_workers * 3}) → {gen_workers} generators"
    )

    # ── Shared state ───────────────────────────────────────
    db_lock = Lock()
    log_lock = Lock()
    crawl_done = 0
    gen_done = 0
    gen_ok = 0

    work_deque: deque = deque(game_list)
    work_lock = Lock()

    task_queue: queue.Queue = queue.Queue(maxsize=crawl_workers * 3)

    # ── Crawler worker (producer) ──────────────────────────
    def crawl_worker():
        nonlocal crawl_done
        while True:
            with work_lock:
                if not work_deque:
                    break
                gid, gname, gorig = work_deque.popleft()

            try:
                chunks = _build_single_game(gid, gname, gorig, plugins, db_lock)
            except Exception as e:
                with db_lock:
                    crawl_done += 1
                    cnt = crawl_done
                msg = f"[crawl {cnt}/{n_games}] {gname}: EXCEPTION {e}"
                with log_lock:
                    log.append(msg)
                print(msg, flush=True)
                continue

            with db_lock:
                crawl_done += 1
                cnt = crawl_done

            msg = f"[crawl {cnt}/{n_games}] {gname}: {chunks} chunks"
            with log_lock:
                log.append(msg)
            print(msg, flush=True)

            if chunks > 0:
                task_queue.put(gname)

    # ── Generator worker (consumer) ────────────────────────
    def gen_worker():
        nonlocal gen_done, gen_ok
        while True:
            item = task_queue.get()
            if item is _SENTINEL:
                task_queue.task_done()
                break

            gname = item
            try:
                result = generate_questions(gname)
            except Exception as e:
                result = {"error": "gen_exception", "message": str(e)}

            with db_lock:
                gen_done += 1
                cnt = gen_done

            if "error" not in result:
                safe_name = re.sub(r"[^\w\-]", "_", gname)[:40]
                out_path = os.path.join(get_work_dir(), safe_name + "_multi_rag.json")
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(result, f, ensure_ascii=False, indent=2)
                with db_lock:
                    gen_ok += 1
                nq = len(result.get("questions", []))
                msg = f"[gen {cnt}/{n_games}] {gname}: {nq} questions ✓"
            else:
                msg = (
                    f"[gen {cnt}/{n_games}] {gname}: "
                    f"ERROR {result.get('message', result['error'])}"
                )

            with log_lock:
                log.append(msg)
            print(msg, flush=True)
            task_queue.task_done()

    # ── Launch both pools ──────────────────────────────────
    crawl_pool = ThreadPoolExecutor(max_workers=crawl_workers)
    gen_pool = ThreadPoolExecutor(max_workers=gen_workers)

    try:
        crawl_futures = [crawl_pool.submit(crawl_worker) for _ in range(crawl_workers)]
        gen_futures = [gen_pool.submit(gen_worker) for _ in range(gen_workers)]

        for f in as_completed(crawl_futures):
            try:
                f.result()
            except Exception as e:
                log.append(f"Crawler thread crashed: {e}")

        for _ in range(gen_workers):
            task_queue.put(_SENTINEL)

        for f in as_completed(gen_futures):
            try:
                f.result()
            except Exception as e:
                log.append(f"Generator thread crashed: {e}")
    finally:
        crawl_pool.shutdown(wait=True)
        gen_pool.shutdown(wait=True)

    log.append(
        f"Pipeline done! Crawl: {crawl_done}/{n_games}, "
        f"Generate: {gen_ok}/{n_games} OK"
    )
    return gen_ok, log
