# -*- coding: utf-8 -*-
"""Bilibili source — B站专栏搜索."""

import json
import re
import time
import urllib.request
import urllib.parse
from typing import List

from .base import SourcePlugin, Chunk
from . import register


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 CodexBot/1.0"
)


# ── 内容过滤规则 ──────────────────────────────────────

# 黑名单：命中任一模式则跳过（除非同时命中白名单）
_BLACKLIST = [
    # 明星姓名（粉丝二创）
    r"肖战", r"华晨宇", r"王源", r"王一博", r"张泽禹",
    r"蔡徐坤", r"朱一龙", r"龚俊", r"易烊千玺", r"王俊凯",
    # 同人圈标记
    r"水仙文", r"同人文", r"CP\s*向", r"all\s*[^\s]*\s*向",
    r"勿上升", r"圈地自萌", r"二改.*二传", r"双洁",
    r"主\S+染", r"主\S+炸", r"主\S+羡", r"冲羡", r"卷炸",
    # 剧本杀（非游戏本体）
    r"剧本杀复盘", r"剧本杀.*解析",
]

# 白名单：命中任一模式则保留（即使命中黑名单）
_WHITELIST = [
    r"全剧情文本", r"剧情解析", r"游戏解析", r"游戏评测",
    r"galgame", r"Galgame", r"GALGAME",
    r"视觉小说", r"文字冒险",
    r"全文本", r"全流程",
    r"评测.*评分", r"无剧透评测",
]


def _filter_article(title: str) -> bool:
    """判断 B 站专栏标题是否与游戏相关。返回 True 表示保留。"""
    # 白名单优先
    for pat in _WHITELIST:
        if re.search(pat, title):
            return True
    # 黑名单过滤
    for pat in _BLACKLIST:
        if re.search(pat, title):
            return False
    return True  # 默认保留


def _classify_content(game_name: str, title: str, body: str) -> bool:
    """调用 AI 判断 B 站文章内容是否适合出题。返回 True 表示保留。"""
    import os as _os

    api_key = _os.environ.get("PIPELINE_API_KEY", "")
    if not api_key:
        return True  # 没有 key 时默认保留

    sample = body[:2000]
    prompt = (
        f"我们正在为《{game_name}》搜集出题素材。"
        "判断以下B站专栏文章是否适合用于为该游戏生成答题题目。\n\n"
        "【保留】文章主要内容围绕《" + game_name + "》展开，"
        "包含对该游戏剧情、角色心理、世界观设定的实质性讨论或分析。\n"
        "【过滤】以下类型必须标记为skip：\n"
        f"1. 讨论的是其他游戏/作品：文章主要讨论的不是《{game_name}》"
        "（即使标题或关键词有重合），必须skip\n"
        "2. 同人文/二创：以游戏角色为素材的原创虚构故事，非讨论原作\n"
        "3. 弱剧情评测：只谈画面/CG/音乐/声优/系统，没有剧情分析\n"
        "4. 纯攻略/成就指南：仅列举操作步骤或收集要素，无剧情讨论\n"
        "5. 粉丝问答/声优访谈/周边新闻/轻小说：没有剧情内容的杂谈\n\n"
        f"文章标题：{title}\n\n"
        f"正文（前2000字）：\n{sample}\n\n"
        '返回JSON（不要markdown）：{"verdict":"keep"或"skip","reason":"一句话理由"}'
    )

    try:
        payload = json.dumps({
            "model": "deepseek-v4-flash",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 200,
            "temperature": 0.1,
        }).encode()
        req = urllib.request.Request(
            "https://api.deepseek.com/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + api_key,
            },
        )
        resp = json.loads(
            urllib.request.urlopen(req, timeout=30).read()
        )
        raw = resp["choices"][0]["message"]["content"].strip()
        # 提取 JSON
        m = re.search(r"\{[^{}]*\}", raw, re.DOTALL)
        if m:
            result = json.loads(m.group(0))
            verdict = result.get("verdict")
            reason = result.get("reason", "?")
        else:
            verdict = "keep"  # 无法解析时保留
            reason = "json_parse_failed: " + raw[:80]
        # 调试日志
        _log_classify(game_name, title[:50], verdict, reason)
        return verdict == "keep"
    except Exception as e:
        _log_classify(game_name, title[:50], "keep(api_error)", str(e)[:80])
        return True  # API 失败时默认保留，避免误杀


def _log_classify(game_name: str, title: str, verdict: str, reason: str) -> None:
    """记录 AI 分类结果到调试日志。"""
    import os as _os2
    try:
        log_dir = _os2.environ.get("QUIZ_DATA_DIR", ".")
        log_path = _os2.path.join(log_dir, "_bilibili_classify.log")
        ts = time.strftime("%H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {verdict:20s} | {game_name[:20]:20s} | {title[:60]:60s} | {reason}\n")
    except Exception:
        pass


# ── 主插件 ─────────────────────────────────────────────

class BilibiliSource(SourcePlugin):
    name = "bilibili"
    display_name = "Bilibili"
    preferred_name_type = "cn"

    def fetch(self, game_name: str, **ctx) -> List[Chunk]:
        chunks: List[Chunk] = []
        orig_name = ctx.get("orig_name", game_name)

        # 用中文名搜索
        self._search_bilibili(game_name, chunks)

        # 回退：中文名和原始名不同时，也用原始名搜索
        if orig_name and orig_name != game_name:
            self._search_bilibili(orig_name, chunks)

        # 去重（按 aid），最多 3 篇
        seen: set = set()
        deduped: List[Chunk] = []
        for ch in chunks:
            key = ch.section  # section 里含 aid
            if key not in seen:
                seen.add(key)
                deduped.append(ch)
        return deduped[:3]

    def _search_bilibili(self, keyword: str, chunks: List[Chunk]) -> None:
        """搜索 B 站专栏并把结果加到 chunks（最多 2 篇）。"""
        try:
            url = (
                "https://api.bilibili.com/x/web-interface/wbi/search/type"
                "?search_type=article&keyword="
                + urllib.parse.quote(keyword + " 剧情解析")
                + "&page=1"
            )
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Referer": "https://www.bilibili.com",
                },
            )
            data = json.loads(
                urllib.request.urlopen(req, timeout=10).read()
            )
            if data.get("code") != 0:
                return

            articles = data.get("data", {}).get("result", [])
            # 第一轮过滤：排除图集
            articles = [a for a in articles if "图" not in a.get("title", "")]
            count = 0
            for a in articles:
                if count >= 2:  # 每个搜索词最多 2 篇，合并后 4→去重→3
                    break
                aid = str(a.get("id", ""))
                if not aid:
                    continue
                title = (
                    a.get("title", "")
                    .replace('<em class="keyword">', "")
                    .replace("</em>", "")
                )
                # 黑白名单过滤
                if not _filter_article(title):
                    continue
                try:
                    time.sleep(0.6)
                    art_url = (
                        "https://api.bilibili.com/x/article/view?id=" + aid
                    )
                    req2 = urllib.request.Request(
                        art_url,
                        headers={
                            "User-Agent": UA,
                            "Referer": "https://www.bilibili.com",
                            "Cookie": "buvid3=codex",
                        },
                    )
                    art_data = json.loads(
                        urllib.request.urlopen(req2, timeout=10).read()
                    )
                    if art_data.get("code") != 0:
                        continue
                    art_info = art_data.get("data", {})
                    content_html = str(art_info.get("content", "") or "")
                    body = re.sub(r"<[^>]+>", "", content_html).strip()
                    if not body:
                        continue
                    # AI 内容质量过滤
                    if not _classify_content(keyword, title, body):
                        continue
                    text = "B站专栏: " + title + "\n" + body
                    chunks.append(
                        Chunk(
                            section="Bilibili/" + aid + "/" + title[:30],
                            text=text[:3000],
                        )
                    )
                    count += 1
                except Exception:
                    continue
        except Exception:
            pass


register(BilibiliSource())
