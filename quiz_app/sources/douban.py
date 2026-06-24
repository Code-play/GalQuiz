# -*- coding: utf-8 -*-
"""Douban source — 豆瓣游戏评论抓取."""

import http.cookiejar
import re
import time
import urllib.parse
import urllib.request
from typing import List, Optional

from .base import SourcePlugin, Chunk
from . import register


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 CodexBot/1.0"
)

_douban_session: Optional[urllib.request.OpenerDirector] = None


class DoubanSource(SourcePlugin):
    name = "douban"
    display_name = "豆瓣"
    preferred_name_type = "cn"

    def setup(self, config=None) -> None:
        global _douban_session
        _douban_session = None  # 重置 session

    def fetch(self, game_name: str, **ctx) -> List[Chunk]:
        chunks: List[Chunk] = []
        try:
            opener = _get_session()
            # Step 1: search
            search_url = (
                "https://www.douban.com/search?cat=3114&q="
                + urllib.parse.quote(game_name)
            )
            req = urllib.request.Request(
                search_url, headers={"User-Agent": UA}
            )
            html = (
                opener.open(req, timeout=10)
                .read()
                .decode("utf-8", errors="replace")
            )

            # Extract first result real URL
            links = re.findall(
                r'<a[^>]*class="nbg"[^>]*href="([^"]+)"', html
            )
            if not links:
                return chunks
            m = re.search(r"url=([^&]+)", links[0])
            if not m:
                return chunks
            detail_url = urllib.parse.unquote(m.group(1))

            # Step 2: extract rating from search results
            ratings = re.findall(
                r'<span class="rating_nums">([^<]+)</span>', html
            )
            rating_text = ratings[0] if ratings else "?"

            time.sleep(0.3)

            # Step 3: get detail page
            req2 = urllib.request.Request(
                detail_url,
                headers={"User-Agent": UA, "Referer": search_url},
            )
            detail = (
                opener.open(req2, timeout=10)
                .read()
                .decode("utf-8", errors="replace")
            )

            # Extract game info
            title_m = re.search(r"<title>([^<]+)</title>", detail)
            game_title = (
                re.sub(r"\s*\(豆瓣\).*", "", title_m.group(1)).strip()
                if title_m
                else game_name
            )

            # Extract review items
            review_items = re.findall(
                r'<div class="main review-item"[^>]*id="(\d+)"[^>]*>(.*?)'
                r"</div>\s*</div>\s*</div>",
                detail,
                re.DOTALL,
            )

            # Build review metadata list
            reviews: list = []
            for rid, rhtml in review_items:
                author_m = re.search(
                    r'<a[^>]*class="name"[^>]*>([^<]+)</a>', rhtml
                )
                author = author_m.group(1).strip() if author_m else "?"
                rtitle_m = re.search(
                    r"<h2[^>]*><a[^>]*>([^<]+)</a></h2>", rhtml
                )
                rtitle = (
                    re.sub(r"<[^>]+>", "", rtitle_m.group(1)).strip()
                    if rtitle_m
                    else ""
                )
                star_m = re.search(r"allstar(\d+)", rhtml)
                star = int(star_m.group(1)) // 10 if star_m else 0
                useful_m = re.search(
                    r'class="action-btn up"[^>]*>\s*(\d+)\s*<', rhtml
                )
                useful = int(useful_m.group(1)) if useful_m else 0
                reviews.append(
                    {
                        "rid": rid,
                        "author": author,
                        "title": rtitle,
                        "star": star,
                        "useful": useful,
                    }
                )

            # Sort by useful, take top 1
            reviews.sort(key=lambda r: r["useful"], reverse=True)
            reviews = reviews[:1]

            # Step 4: fetch full content for each review
            for rv in reviews:
                try:
                    time.sleep(0.5)
                    rev_url = f'https://www.douban.com/review/{rv["rid"]}/'
                    rhtml = (
                        opener.open(
                            urllib.request.Request(
                                rev_url,
                                headers={
                                    "User-Agent": UA,
                                    "Referer": detail_url,
                                },
                            ),
                            timeout=10,
                        )
                        .read()
                        .decode("utf-8", errors="replace")
                    )

                    content_m = re.search(
                        r'<div id="link-report-\d+">(.*?)</div>\s*'
                        r'<div class="review-bar">',
                        rhtml,
                        re.DOTALL,
                    )
                    if not content_m:
                        content_m = re.search(
                            r'<div id="link-report-\d+">(.*?)'
                            r'<div id="dale_game',
                            rhtml,
                            re.DOTALL,
                        )
                    if content_m:
                        text = re.sub(
                            r"<br\s*/?>", "\n", content_m.group(1)
                        )
                        text = re.sub(r"<[^>]+>", "", text)
                        text = text.strip()
                        if len(text) > 50:
                            section = (
                                "Review/豆瓣评测/"
                                + rv["author"]
                                + "/"
                                + (rv["title"] or "Review")
                            )
                            chunks.append(
                                Chunk(section=section, text=text[:2000])
                            )
                except Exception:
                    pass

            # Add game summary
            summary_text = f"豆瓣: {game_title} (评分: {rating_text})\n"
            if reviews:
                summary_text += f"精选评测 {len(reviews)} 篇\n"
            chunks.append(Chunk(section="Douban", text=summary_text))

        except Exception:
            pass
        return chunks


def _get_session() -> urllib.request.OpenerDirector:
    global _douban_session
    if _douban_session is not None:
        return _douban_session
    cj = http.cookiejar.CookieJar()
    _douban_session = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cj)
    )
    return _douban_session


register(DoubanSource())
