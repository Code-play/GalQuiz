# -*- coding: utf-8 -*-
"""Build FTS5 index — multi-source crawl + index construction."""

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from typing import Dict, List, Optional, Tuple, Any

from ._state import _db_path, _games_file, get_work_dir
from .config import load_config
from .db import init_db, insert_chunks


def _build_single_game(
    gid: str, gname: str, gorig: str,
    plugins: list, db_lock: Lock,
) -> int:
    """Build FTS5 index for one game (sources fetched in parallel).

    Caller must hold or serialize db_lock for the returned write phase.
    Returns total chunks inserted.
    """
    cn_name = gname
    orig_name = gorig or gname
    game_chunks = 0

    local_conn = sqlite3.connect(_db_path())

    # Clean stale duplicates (serialized)
    with db_lock:
        stale_ids = [
            r[0] for r in
            local_conn.execute(
                "SELECT game_id FROM game_names WHERE display_name=? AND game_id!=?",
                (gname, gid),
            ).fetchall()
        ]
        for sid in stale_ids:
            local_conn.execute("DELETE FROM chunks WHERE game=?", (sid,))
            local_conn.execute("DELETE FROM meta WHERE game=?", (sid,))
            local_conn.execute("DELETE FROM game_names WHERE game_id=?", (sid,))
        if stale_ids:
            local_conn.commit()

    def fetch_one(plugin):
        if plugin.preferred_name_type == "cn":
            search_name = cn_name
        elif plugin.preferred_name_type == "orig":
            search_name = orig_name
        else:
            search_name = gname
        return plugin.name, plugin.fetch(
            search_name,
            db_path=_db_path(),
            orig_name=orig_name,
            cn_name=cn_name,
        )

    with ThreadPoolExecutor(max_workers=len(plugins)) as executor:
        futures = {
            executor.submit(fetch_one, p): p.name for p in plugins
        }
        for future in as_completed(futures):
            src_name = futures[future]
            try:
                __, chunks = future.result()
                chunks_d = [
                    {"section": c.section, "text": c.text}
                    for c in chunks
                ]
                with db_lock:
                    insert_chunks(local_conn, src_name, gid, gname, chunks_d)
                game_chunks += len(chunks_d)
            except Exception as e:
                print(f"  [WARN] source '{src_name}' failed for '{gname}': {e}", flush=True)

    local_conn.close()
    return game_chunks


def build_index(
    config: Optional[Dict[str, Any]] = None,
    limit: Optional[int] = None,
    game: Optional[str] = None,
) -> Tuple[int, List[str]]:
    """构建 FTS5 全文索引。

    Returns:
        (total_chunks, log_lines)
    """
    from .sources import list_enabled

    if config is None:
        config = load_config()

    plugins = list_enabled(config)

    # 解析游戏列表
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
                log.append(f"ERROR: '{gn}' not found in games list")
                return 0, log
        log.append(
            f"Building {len(game_list)} specified game(s): "
            + ", ".join(d for _, d, _ in game_list)
        )
    else:
        # 全量构建：同名作品按 bgm rank 去重
        def _rank_priority(g):
            r = g.get("rank") or 0
            return -1 if r == 0 else (10000 - r)
        all_games.sort(key=_rank_priority, reverse=True)
        seen_cn: set = set()
        game_list: List[Tuple[str, str, str]] = []
        for g in all_games:
            cn = g.get("name_cn") or g.get("name", "")
            if not cn:
                continue
            if cn in seen_cn:
                log.append(f"  Skipped duplicate: {cn} (id={g['id']}, lower rank)")
                continue
            seen_cn.add(cn)
            game_list.append((str(g["id"]), cn, g.get("name", "")))
        if limit:
            game_list = game_list[:limit]

    log.append(
        f"Indexing {len(game_list)} games from {len(plugins)} sources "
        f"({', '.join(p.name for p in plugins)})"
    )

    # Ensure tables exist
    init_db().close()

    pipeline_cfg = config.get("pipeline", {})
    max_workers = pipeline_cfg.get("max_workers", 8)

    db_lock = Lock()
    log_lock = Lock()
    total_chunks = 0
    completed = 0

    def build_one_game(gid, gname, gorig, idx):
        nonlocal total_chunks, completed
        game_chunks = _build_single_game(gid, gname, gorig, plugins, db_lock)

        with db_lock:
            total_chunks += game_chunks
            completed += 1
        with log_lock:
            try:
                log.append(
                    f"[{completed}/{len(game_list)}] {gname}: {game_chunks} chunks"
                )
            except Exception:
                log.append(f"[{completed}/{len(game_list)}] (game #{idx})")

        return game_chunks

    log.append(f"Using {max_workers} workers for {len(game_list)} games")

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(build_one_game, gid, gname, gorig, i): i
            for i, (gid, gname, gorig) in enumerate(game_list)
        }
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as e:
                with log_lock:
                    log.append(f"[ERROR] game #{futures[future]}: {e}")

    log.append(f"Done! Total chunks: {total_chunks}")
    return total_chunks, log
