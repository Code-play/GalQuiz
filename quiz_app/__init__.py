# -*- coding: utf-8 -*-
"""GalRAG — Multi-source RAG engine for Galgame quiz generation.

Public API (backward-compatible with legacy multi_rag.py):
    set_work_dir(path)        — Set data directory
    get_work_dir()            — Get current data directory
    load_config()             — Load pipeline_config.json
    filter_games(...)         — Filter qualifying games from Bangumi dump
    allocate_questions(...)   — IPF question allocation
    build_index(...)          — Build FTS5 index
    pipeline_build_generate() — Producer-consumer pipeline
    generate_questions(name)  — Generate questions via DeepSeek
    review_questions(...)     — Review & score question sets
    search_sources(query)     — Search FTS5 index
    init_db()                 — Initialize SQLite FTS5 tables

Subpackages:
    quiz_app.sources          — Source plugin registry & plugins
"""

from ._state import set_work_dir, get_work_dir
from .config import load_config
from .db import init_db, _fts5_escape, search_all_sources
from .filter import filter_games
from .allocate import allocate_questions
from .build import build_index, _build_single_game
from .pipeline import pipeline_build_generate
from .generate import generate_questions
from .review import review_questions, review_single_question

__all__ = [
    "set_work_dir", "get_work_dir",
    "load_config",
    "init_db", "_fts5_escape", "search_all_sources",
    "filter_games",
    "allocate_questions",
    "build_index", "_build_single_game",
    "pipeline_build_generate",
    "generate_questions",
    "review_questions", "review_single_question",
]
