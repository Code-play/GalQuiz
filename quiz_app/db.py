# -*- coding: utf-8 -*-
"""SQLite FTS5 database operations."""

import sqlite3
from typing import Dict, List

from ._state import _db_path


def _fts5_escape(name: str) -> str:
    """Quote FTS5 special chars (~ * " etc)."""
    return '"' + name.replace('"', '""') + '"'


def init_db() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path())
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS chunks "
        "USING fts5(source, game, section, content)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS meta "
        "(source TEXT, game TEXT, title TEXT, url TEXT, chunk_count INTEGER, "
        "PRIMARY KEY(source, game))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS game_names "
        "(game_id TEXT PRIMARY KEY, display_name TEXT)"
    )
    conn.commit()
    return conn


def insert_chunks(
    conn: sqlite3.Connection,
    source: str,
    game_id: str,
    game_name: str,
    chunks: List[dict],
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO game_names VALUES(?,?)",
        (str(game_id), game_name),
    )
    conn.execute(
        "DELETE FROM chunks WHERE source=? AND game=?", (source, str(game_id))
    )
    for ch in chunks:
        conn.execute(
            "INSERT INTO chunks VALUES(?,?,?,?)",
            (source, str(game_id), ch.get("section", ""), ch["text"]),
        )
    conn.execute(
        "INSERT OR REPLACE INTO meta VALUES(?,?,?,?,?)",
        (source, str(game_id), game_name, "", len(chunks)),
    )
    conn.commit()


def search_all_sources(
    conn: sqlite3.Connection,
    game_name: str,
    limit_per_source: int = 3,
) -> List[dict]:
    # 先按显示名查 game_id，再用 ID 去 FTS5 搜（FTS5 game 列存的是数字 ID）
    query_id = game_name
    name_rows = conn.execute(
        "SELECT game_id FROM game_names WHERE display_name=? COLLATE NOCASE",
        (game_name,),
    ).fetchall()
    if name_rows:
        query_id = name_rows[0][0]
    else:
        like_rows = conn.execute(
            "SELECT game_id FROM game_names WHERE display_name LIKE ? LIMIT 1",
            (f"%{game_name}%",),
        ).fetchall()
        if like_rows:
            query_id = like_rows[0][0]

    rows = conn.execute(
        "SELECT source, section, content FROM chunks "
        "WHERE game MATCH ? ORDER BY rank LIMIT ?",
        (_fts5_escape(query_id), limit_per_source * 6),
    ).fetchall()
    return [{"source": r[0], "section": r[1], "text": r[2]} for r in rows]
