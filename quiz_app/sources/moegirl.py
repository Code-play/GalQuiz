# -*- coding: utf-8 -*-
"""Moegirl source — 萌娘百科 MediaWiki API."""

import json
import urllib.request
import urllib.parse
from typing import List

from .base import SourcePlugin, Chunk
from ._utils import chunk_wiki_text
from . import register


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 CodexBot/1.0"
)


class MoegirlSource(SourcePlugin):
    name = "moegirl"
    display_name = "萌娘百科"
    preferred_name_type = "cn"

    def fetch(self, game_name: str, **ctx) -> List[Chunk]:
        chunks: List[Chunk] = []
        try:
            url = (
                "https://zh.moegirl.org.cn/api.php"
                "?action=opensearch&search="
                + urllib.parse.quote(game_name)
                + "&format=json&limit=3"
            )
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            data = json.loads(
                urllib.request.urlopen(req, timeout=15).read()
            )
            if len(data) < 4 or not data[1]:
                return chunks
            title = data[1][0]
            url2 = (
                "https://zh.moegirl.org.cn/api.php"
                "?action=query&titles="
                + urllib.parse.quote(title)
                + "&prop=extracts&explaintext=1&format=json"
            )
            req2 = urllib.request.Request(url2, headers={"User-Agent": UA})
            data2 = json.loads(
                urllib.request.urlopen(req2, timeout=20).read()
            )
            for p in data2.get("query", {}).get("pages", {}).values():
                text = p.get("extract", "")
                if text:
                    chunks = chunk_wiki_text(text)
        except Exception:
            pass
        return chunks


register(MoegirlSource())
