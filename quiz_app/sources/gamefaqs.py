# -*- coding: utf-8 -*-
"""GameFAQs source — 游戏详情/FAQ/评测抓取."""

import gzip
import http.cookiejar
import json
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from typing import List, Optional, Dict, Any

from .base import SourcePlugin, Chunk
from . import register


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 CodexBot/1.0"
)

_games_name_map: Optional[Dict[str, dict]] = None
_gf_opener: Optional[urllib.request.OpenerDirector] = None


class GamefaqsSource(SourcePlugin):
    name = "gamefaqs"
    display_name = "GameFAQs"
    preferred_name_type = "orig"

    def setup(self, config: Optional[Dict[str, Any]] = None) -> None:
        global _gf_opener, _games_name_map
        _gf_opener = None
        _games_name_map = None

    def fetch(self, game_name: str, **ctx) -> List[Chunk]:
        chunks: List[Chunk] = []
        try:
            opener = _get_opener()
            db_path = ctx.get("db_path", "")

            # Look up Wikipedia EN title from DB for better search
            # 用 cn_name 匹配 game_names.display_name（因为 game_name 可能是日文原名）
            display_name = ctx.get("cn_name", game_name)
            extra_candidates: List[str] = []
            if db_path and os.path.exists(db_path):
                try:
                    conn = sqlite3.connect(db_path)
                    gid_row = conn.execute(
                        "SELECT game_id FROM game_names WHERE display_name=?",
                        (display_name,),
                    ).fetchone()
                    lookup_id = gid_row[0] if gid_row else game_name
                    rows = conn.execute(
                        "SELECT content FROM chunks "
                        "WHERE source='wikipedia' AND game=? "
                        "AND section='Wikipedia/EN'",
                        (str(lookup_id),),
                    ).fetchall()
                    conn.close()
                    for (ct,) in rows:
                        m = re.search(r"English title:\s*(.+)", ct)
                        if m:
                            extra_candidates.append(m.group(1).strip())
                except Exception:
                    pass

            results = _gf_search(
                opener,
                display_name,
                extra_candidates=extra_candidates if extra_candidates else None,
            )
            if not results:
                return chunks

            game_url = results[0].get("url", "")
            if not game_url:
                return chunks

            base_url = "https://gamefaqs.gamespot.com" + game_url
            url_prefix = re.escape(game_url)

            # 只抓取用户评测，不抓详情页和FAQ（含平台/发售日等无效信息）
            reviews_html = _gf_request(
                opener,
                base_url + "/reviews",
                referer=base_url,
            )
            if reviews_html:
                review_urls = re.findall(
                    r'href="(' + url_prefix + r'/reviews/\d+)"',
                    reviews_html,
                )
                for rev_path in review_urls[:3]:
                    rev_html = _gf_request(
                        opener,
                        "https://gamefaqs.gamespot.com"
                        + rev_path
                        + "?print=1",
                        referer=base_url + "/reviews",
                    )
                    if rev_html:
                        chunks.extend(_gf_extract_review(rev_html))
                    time.sleep(0.5)
        except Exception:
            pass
        return chunks


# ── helpers ─────────────────────────────────────────────


def _load_games_name_map() -> Dict[str, dict]:
    global _games_name_map
    if _games_name_map is not None:
        return _games_name_map
    _games_name_map = {}

    # 优先从 multi_rag 的工作目录加载，回退到相对 __file__ 路径
    games_file = None
    try:
        from multi_rag import get_work_dir
        wd = get_work_dir()
        candidate = os.path.join(wd, "all_qualifying_games.json")
        if os.path.exists(candidate):
            games_file = candidate
    except Exception:
        pass
    if not games_file:
        games_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "..",
            "data",
            "all_qualifying_games.json",
        )
    try:
        with open(games_file, "r", encoding="utf-8") as f:
            games = json.load(f)
        for g in games:
            cn = g.get("name_cn", "")
            orig = g.get("name", "")
            if cn:
                _games_name_map[cn] = {"name": orig, "name_cn": cn}
            if orig and orig != cn:
                _games_name_map[orig] = {"name": orig, "name_cn": cn}
    except Exception:
        pass
    return _games_name_map


def _get_opener() -> urllib.request.OpenerDirector:
    global _gf_opener
    if _gf_opener is not None:
        return _gf_opener
    cj = http.cookiejar.CookieJar()
    _gf_opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cj)
    )
    try:
        req = urllib.request.Request(
            "https://gamefaqs.gamespot.com/",
            headers={
                "User-Agent": UA,
                "Accept": "text/html",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        _gf_opener.open(req, timeout=10)
    except Exception:
        pass
    return _gf_opener


def _gf_request(
    opener: urllib.request.OpenerDirector,
    url: str,
    timeout: int = 15,
    referer: Optional[str] = None,
) -> Optional[str]:
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    }
    if referer:
        headers["Referer"] = referer
    try:
        req = urllib.request.Request(url, headers=headers)
        resp = opener.open(req, timeout=timeout)
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return None


def _gf_search(
    opener: urllib.request.OpenerDirector,
    game_name: str,
    extra_candidates: Optional[List[str]] = None,
) -> List[dict]:
    name_map = _load_games_name_map()
    search_name = game_name
    info = name_map.get(game_name)
    if info and info.get("name"):
        search_name = info["name"]

    candidates: List[str] = []
    if extra_candidates:
        for ec in extra_candidates:
            if ec and ec not in candidates:
                candidates.append(ec)
    if search_name not in candidates:
        candidates.append(search_name)
    if search_name != game_name and game_name not in candidates:
        candidates.append(game_name)

    ascii_name = re.sub(r"[^\x00-\x7F]", "", search_name).strip()
    if ascii_name and ascii_name not in candidates:
        candidates.append(ascii_name)

    for term in candidates:
        if not term.strip():
            continue
        try:
            url = (
                "https://gamefaqs.gamespot.com/ajax/home_game_search?term="
                + urllib.parse.quote(term)
            )
            headers = {
                "User-Agent": UA,
                "Accept": "application/json",
                "Referer": "https://gamefaqs.gamespot.com/games",
                "X-Requested-With": "XMLHttpRequest",
            }
            req = urllib.request.Request(url, headers=headers)
            resp = opener.open(req, timeout=10)
            data = json.loads(resp.read())
            if (
                isinstance(data, list)
                and len(data) > 0
                and data[0].get("product")
            ):
                return data
        except Exception:
            continue
    return []


def _gf_extract_review(html: str) -> List[Chunk]:
    chunks: List[Chunk] = []
    reviewer_m = re.search(
        r'<h2[^>]*class="[^"]*title[^"]*"[^>]*>'
        r'(?:Review by\s*)?<a[^>]*>([^<]+)</a>',
        html,
    )
    reviewer = reviewer_m.group(1).strip() if reviewer_m else "Anonymous"
    rtitle_m = re.search(
        r'<div class="ffaq">\s*<h3>([^<]+)</h3>', html
    )
    rtitle = rtitle_m.group(1).strip() if rtitle_m else "Review"

    ffaq_divs = re.findall(
        r'<div class="ffaq">(.*?)</div>', html, re.DOTALL
    )
    for div in ffaq_divs:
        if div.strip().startswith("<h3>"):
            continue
        text = re.sub(r"<br\s*/?>", "\n", div)
        text = re.sub(r"<[^>]+>", "", text)
        text = text.strip()
        if len(text) < 30:
            continue
        subs = re.split(
            r"(?=(?:Story|Graphics|Sound|Music|Gameplay|Characters|"
            r"Plot|Pros|Cons|Conclusion|Overall|Rating)\s*:)",
            text,
            flags=re.IGNORECASE,
        )
        for sub in subs:
            sub = sub.strip()
            if len(sub) < 20:
                continue
            chunks.append(
                Chunk(
                    section="GameFAQs/Review/" + reviewer + "/" + rtitle,
                    text=sub,
                )
            )

    rating_m = re.search(
        r'class="[^"]*rev_score[^"]*"[^>]*>(\d+)</div>', html
    )
    if rating_m:
        chunks.append(
            Chunk(
                section="GameFAQs/Review/" + reviewer + "/Rating",
                text="User Rating: " + rating_m.group(1) + "/10",
            )
        )
    return chunks


register(GamefaqsSource())
