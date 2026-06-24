# -*- coding: utf-8 -*-
"""Shared module state: work directory, sentinel, path helpers."""

import os

_work_dir: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SENTINEL = object()  # producer-consumer shutdown signal


def set_work_dir(path: str) -> None:
    """设置数据目录（main.py 导入时调用，指向 DATA_DIR）。"""
    global _work_dir
    _work_dir = os.path.abspath(path)


def get_work_dir() -> str:
    return _work_dir


def _db_path() -> str:
    return os.path.join(_work_dir, "multi_rag.db")


def _games_file() -> str:
    return os.path.join(_work_dir, "all_qualifying_games.json")


def _allocation_file() -> str:
    return os.path.join(_work_dir, "allocation.json")


def _hot_persons_file() -> str:
    return os.path.join(_work_dir, "game_hot_persons.json")
