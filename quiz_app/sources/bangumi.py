# -*- coding: utf-8 -*-
"""Bangumi source — 本地 jsonlines 数据库."""

import json
import os
from typing import List, Optional, Dict, Any

from .base import SourcePlugin, Chunk
from . import register


# 默认路径（可被 setup() 覆盖，建议在 pipeline_config.json 中配置）
_bangumi_file = "./bgm_dump/subject.jsonlines"
_bangumi_cache: Optional[Dict[str, dict]] = None


class BangumiSource(SourcePlugin):
    name = "bangumi"
    display_name = "Bangumi"
    preferred_name_type = "both"

    def setup(self, config: Optional[Dict[str, Any]] = None) -> None:
        global _bangumi_file, _bangumi_cache
        if config:
            src_cfg = config.get("sources", {}).get("bangumi", {})
            lp = src_cfg.get("local_path", "")
            if lp and os.path.exists(lp):
                _bangumi_file = lp
        _bangumi_cache = None  # 重置以便重新加载

    def fetch(self, game_name: str, **ctx) -> List[Chunk]:
        bgm = _load()
        item = bgm.get(game_name.lower())
        if not item:
            return []

        text = f"名称: {item.get('name_cn', '') or item.get('name', '')}"
        if item.get("name"):
            text += f" / {item['name']}"
        if item.get("score"):
            text += f"\n评分: {item['score']}"
        if item.get("rank"):
            text += f" | 排名: {item['rank']}"
        if item.get("date"):
            text += f"\n发售日: {item['date']}"
        if item.get("summary"):
            text += f"\n简介: {item['summary']}"
        tags = item.get("tags", [])
        if tags:
            text += "\n标签: " + ", ".join(
                [t.get("name", "") for t in tags[:10]]
            )
        return [Chunk(section="Bangumi", text=text)]


def _load() -> Dict[str, dict]:
    global _bangumi_cache
    if _bangumi_cache is not None:
        return _bangumi_cache
    _bangumi_cache = {}
    try:
        with open(_bangumi_file, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    item = json.loads(line)
                    if item.get("type") == 4:
                        name = item.get("name_cn", "") or item.get("name", "")
                        if name:
                            _bangumi_cache[name.lower()] = item
                except Exception:
                    pass
    except Exception:
        pass
    return _bangumi_cache


register(BangumiSource())
