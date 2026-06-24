# -*- coding: utf-8 -*-
"""Configuration loader — reads pipeline_config.json."""

import json
import os
from typing import Dict, Any, Optional

from ._state import get_work_dir

_config_cache: Optional[Dict[str, Any]] = None


def load_config() -> Dict[str, Any]:
    """加载 pipeline_config.json（带缓存）。"""
    global _config_cache
    path = os.path.join(get_work_dir(), "pipeline_config.json")
    if _config_cache is not None:
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return _config_cache or {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            _config_cache = json.load(f)
    except Exception:
        _config_cache = {}
    return _config_cache or {}
