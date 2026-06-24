# -*- coding: utf-8 -*-
"""Wikipedia source — MediaWiki API 抓取，按章节标题锚点截取内容."""

import json
import re
import urllib.request
import urllib.parse
from typing import List, Optional

from .base import SourcePlugin, Chunk
from ._utils import chunk_wiki_text
from . import register


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 CodexBot/1.0"
)

# ── 章节筛选：按 mw-heading2 锚点截取 ──────────────────────

_HEADING_RE = re.compile(
    r'<div[^>]*class="[^"]*mw-heading\s+mw-heading2[^"]*"[^>]*>'
    r'.*?<h2[^>]*>(.*?)</h2>',
    re.DOTALL | re.IGNORECASE,
)

_SUMMARY_KEYWORDS = [
    "概要", "劇情", "剧情", "故事", "簡介", "简介",
    "情節", "情节", "大綱", "大纲",
    "あらすじ", "ストーリー",
    "synopsis", "plot", "story",
]


def _wiki_is_summary(title: str) -> bool:
    """判断 heading 标题是否为剧情/概要相关章节。"""
    clean = re.sub(r"<[^>]+>", "", title).strip()
    lower = clean.lower()
    return any(kw.lower() in lower for kw in _SUMMARY_KEYWORDS)


def _wiki_slice_by_heading(html: str, max_sections: int = 4):
    """从首个匹配的 h2 标题起，截取 max_sections 个章节（含自身）。

    返回 (body, matched)：
    - body: 截取后的 HTML（或全文，如果没匹配到）
    - matched: 是否找到了匹配的剧情/概要标题

    规则：
    1. 找到所有 mw-heading2 标题
    2. 定位首个「概要/剧情/故事/...」标题
    3. 从该标题截到它之后第 max_sections 个标题之前
    4. 如果匹配的正是第一个 h2，丢弃前面的导语（infobox 等）
    5. 如果没找到匹配标题，回退返回全文（matched=False）
    """
    headings = list(_HEADING_RE.finditer(html))
    if not headings:
        return html, False

    # 找首个剧情/概要标题
    start_idx: Optional[int] = None
    for i, m in enumerate(headings):
        if _wiki_is_summary(m.group(1)):
            start_idx = i
            break

    if start_idx is None:
        # 没找到匹配标题，回退返回全文
        return html, False

    start_pos = headings[start_idx].start()

    # 最多取 max_sections 个章节
    end_idx = start_idx + max_sections
    if end_idx < len(headings):
        end_pos = headings[end_idx].start()
    else:
        end_pos = len(html)

    # 如果匹配的是第一个 h2，丢弃前面的导语/信息框
    if start_idx == 0:
        result = html[headings[0].start():end_pos]
    else:
        result = html[start_pos:end_pos]

    return result, True


# ── 主插件 ─────────────────────────────────────────────────

class WikipediaSource(SourcePlugin):
    name = "wikipedia"
    display_name = "Wikipedia"
    preferred_name_type = "cn"

    def fetch(self, game_name: str, **ctx) -> List[Chunk]:
        chunks: List[Chunk] = []
        orig_name = ctx.get("orig_name", game_name)

        # 主路径：中文维基百科
        zh_chunks, zh_matched = self._fetch_from_wiki(game_name, "zh")

        # 回退：中文没匹配到游戏章节 → 用原始名（英文名）再搜中文维基
        if not zh_matched and orig_name and orig_name != game_name:
            zh_chunks, zh_matched = self._fetch_from_wiki(orig_name, "zh")

        if zh_matched:
            chunks.extend(zh_chunks)

        return chunks

    def _fetch_from_wiki(self, search_term: str, lang: str):
        """从指定语言的维基百科抓取并提取游戏相关内容。

        返回 (chunks, matched) — matched 表示是否找到了剧情章节。
        """
        chunks: List[Chunk] = []
        matched = False
        try:
            base_api = f"https://{lang}.wikipedia.org/w/api.php"
            # Step 1: 搜索
            url = (
                base_api
                + "?action=opensearch&search="
                + urllib.parse.quote(search_term)
                + "&format=json&limit=3"
            )
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            data = json.loads(urllib.request.urlopen(req, timeout=10).read())
            if not data or len(data) < 2 or not data[1]:
                return chunks, False
            title = data[1][0].replace(" ", "_")

            # Step 2: 抓取完整页面
            page_url = f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(title)
            req2 = urllib.request.Request(page_url, headers={"User-Agent": UA})
            html = (
                urllib.request.urlopen(req2, timeout=15)
                .read()
                .decode("utf-8", errors="replace")
            )

            # 提取正文区域
            m = re.search(
                r'<div[^>]*id="mw-content-text"[^>]*>(.*?)<div[^>]*id="catlinks"',
                html,
                re.DOTALL,
            )
            if not m:
                return chunks, False

            # ★ 按章节标题锚点截取
            body, matched = _wiki_slice_by_heading(m.group(1))

            # 清洗 HTML
            body = re.sub(
                r"<(style|script)[^>]*>.*?</\1>", "", body, flags=re.DOTALL
            )
            body = re.sub(
                r'<div[^>]*class="[^"]*toc[^"]*"[^>]*>.*?</div>',
                "", body, flags=re.DOTALL,
            )
            body = re.sub(
                r'<div[^>]*class="[^"]*navbox[^"]*"[^>]*>.*?</div>\s*</div>',
                "", body, flags=re.DOTALL,
            )
            body = re.sub(
                r'<table[^>]*class="[^"]*metadata[^"]*"[^>]*>.*?</table>',
                "", body, flags=re.DOTALL,
            )
            body = re.sub(
                r"<sup[^>]*>.*?</sup>", "", body,
            )
            body = re.sub(
                r'<span[^>]*class="[^"]*mw-editsection[^"]*"[^>]*>.*?</span>',
                "", body,
            )
            body = re.sub(r"<[^>]+>", "", body)

            # 清理脚注残留和引用标记
            body = re.sub(r"\n\^[^\n]*", "", body)
            body = re.sub(r"\[[^\]]*?\d+[^\]]*?\]", "", body)
            body = re.sub(r"&#91;\d+&#93;", "", body)
            body = re.sub(r"\n{3,}", "\n\n", body).strip()

            if body:
                chunks = chunk_wiki_text(body, max_chunk=1500)

            # Step 3: 查英文标题（仅中文维基做）
            if lang == "zh":
                try:
                    url3 = (
                        base_api
                        + "?action=query&titles="
                        + urllib.parse.quote(title)
                        + "&prop=langlinks&lllimit=5&redirects=1&format=json"
                    )
                    req3 = urllib.request.Request(url3, headers={"User-Agent": UA})
                    data3 = json.loads(
                        urllib.request.urlopen(req3, timeout=8).read()
                    )
                    pages = data3.get("query", {}).get("pages", {})
                    for _pid, page in pages.items():
                        for ll in page.get("langlinks", []):
                            if ll["lang"] == "en":
                                chunks.append(
                                    Chunk(
                                        section="Wikipedia/EN",
                                        text="English title: " + ll["*"],
                                    )
                                )
                                break
                except Exception:
                    pass

        except Exception:
            pass
        return chunks, matched


register(WikipediaSource())
