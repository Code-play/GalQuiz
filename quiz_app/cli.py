# -*- coding: utf-8 -*-
"""CLI entry point for quiz_app package.

Usage:
  python -m quiz_app.cli filter|allocate|pipeline|build|search|generate|review
  python -m quiz_app.cli build --limit 10
  python -m quiz_app.cli generate "CLANNAD"
"""

import json
import os
import re
import sys
from typing import List

from ._state import get_work_dir, set_work_dir
from .filter import filter_games
from .allocate import allocate_questions
from .build import build_index
from .pipeline import pipeline_build_generate
from .generate import generate_questions
from .db import _db_path
from .db import search_all_sources
# search_sources utility
import sqlite3


def search_sources(query: str) -> str:
    """搜索 FTS5 索引，返回格式化的文本。"""
    conn = sqlite3.connect(_db_path())
    rows = search_all_sources(conn, query)
    conn.close()
    if not rows:
        return f"No results for '{query}'"
    lines = []
    for ch in rows:
        lines.append(f"[{ch['source']}/{ch['section']}] {ch['text'][:200]}")
        lines.append("---")
    return "\n".join(lines)


def main():
    if "QUIZ_DATA_DIR" in os.environ:
        set_work_dir(os.environ["QUIZ_DATA_DIR"])

    cmd = sys.argv[1] if len(sys.argv) > 1 else ""

    if cmd == "build":
        limit = (
            int(sys.argv[sys.argv.index("--limit") + 1])
            if "--limit" in sys.argv
            else None
        )
        game_names: List[str] = []
        i = 0
        while i < len(sys.argv):
            if sys.argv[i] == "--game" and i + 1 < len(sys.argv):
                val = sys.argv[i + 1]
                for k in range(i + 1, len(sys.argv)):
                    if sys.argv[k].startswith("--"):
                        val = " ".join(sys.argv[i + 1 : k])
                        break
                game_names.extend(
                    [g.strip() for g in val.split(",") if g.strip()]
                )
                i += 1
            i += 1

        game_arg = ",".join(game_names) if game_names else None
        total, log = build_index(limit=limit, game=game_arg)
        for line in log:
            print(line)

    elif cmd == "search":
        query = " ".join(sys.argv[2:])
        print(search_sources(query))

    elif cmd == "generate":
        game = " ".join(sys.argv[2:])
        result = generate_questions(game)
        out = os.path.join(
            get_work_dir(),
            re.sub(r"[^\w\-]", "_", game)[:40] + "_multi_rag.json",
        )
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"Saved: {out}")
        for q in result.get("questions", []):
            print(f"  Q: {q['question'][:80]}")

    elif cmd == "review":
        args = sys.argv[2:]
        parallel = None
        input_file = None
        output_file = None
        i = 0
        while i < len(args):
            if args[i] == "--parallel" and i + 1 < len(args):
                parallel = int(args[i + 1])
                i += 2
            elif not input_file:
                input_file = args[i]
                i += 1
            elif not output_file:
                output_file = args[i]
                i += 1
            else:
                i += 1
        if input_file:
            from .review import review_questions
            review_questions(input_file, output_file, parallel)
        else:
            print(
                "Usage: python -m quiz_app.cli review <input.json> [output.json] "
                "[--parallel N]"
            )

    elif cmd == "filter":
        dry_run = "--dry-run" in sys.argv
        count, log = filter_games(dry_run=dry_run)
        for line in log:
            print(line)
        if dry_run:
            print(f"\n[DRY RUN] {count} games would be saved. Remove --dry-run to apply.")

    elif cmd == "allocate":
        dry_run = "--dry-run" in sys.argv
        count, log = allocate_questions(dry_run=dry_run)
        for line in log:
            print(line)
        if dry_run:
            print(f"\n[DRY RUN] {count} games allocated. Remove --dry-run to apply.")

    elif cmd == "pipeline":
        limit = (
            int(sys.argv[sys.argv.index("--limit") + 1])
            if "--limit" in sys.argv
            else None
        )
        game = None
        for k in range(len(sys.argv)):
            if sys.argv[k] == "--game" and k + 1 < len(sys.argv):
                start = k + 1
                end = start
                while end < len(sys.argv) and not sys.argv[end].startswith("--"):
                    end += 1
                game = " ".join(sys.argv[start:end])
                break
        count, log = pipeline_build_generate(game=game, limit=limit)
        for line in log:
            print(line)

    else:
        print("Usage: python -m quiz_app.cli filter|allocate|pipeline|build|search|generate|review")


if __name__ == "__main__":
    main()
