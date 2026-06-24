# -*- coding: utf-8 -*-
"""RAG question generation via DeepSeek API."""

import json
import os
import re
import sqlite3
import time
import urllib.request
from typing import Dict, List, Optional

from ._state import _db_path, _allocation_file, _hot_persons_file, get_work_dir
from .config import load_config
from .db import _fts5_escape


def generate_questions(game_name: str) -> dict:
    """从多源数据生成单选题，返回 {questions: [...], _game: ..., ...}。"""
    config = load_config()
    gen_cfg = config.get("generation", {})

    api_endpoint = gen_cfg.get("api_endpoint", "https://api.deepseek.com/chat/completions")
    api_key = gen_cfg.get("api_key", "") or os.environ.get("PIPELINE_API_KEY", "")
    model = gen_cfg.get("model", "deepseek-v4-flash")
    temperature = gen_cfg.get("temperature", 0.3)
    total_budget = gen_cfg.get("total_budget_chars", 20000)
    user_agent = gen_cfg.get(
        "user_agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 CodexBot/1.0",
    )

    if not api_key:
        return {"error": "no_api_key", "message": "PIPELINE_API_KEY not set"}

    conn = sqlite3.connect(_db_path())
    # Resolve name → game_id (case-insensitive, with fuzzy fallback)
    rows = conn.execute(
        "SELECT game_id FROM game_names WHERE display_name=? COLLATE NOCASE",
        (game_name,),
    ).fetchall()
    if rows:
        game_id = rows[0][0]
    else:
        like_rows = conn.execute(
            "SELECT game_id FROM game_names WHERE display_name LIKE ? LIMIT 1",
            (f"%{game_name}%",),
        ).fetchall()
        game_id = like_rows[0][0] if like_rows else game_name

    all_rows = conn.execute(
        "SELECT source, section, content FROM chunks WHERE game MATCH ? ORDER BY rank",
        (_fts5_escape(game_id),),
    ).fetchall()
    conn.close()

    if not all_rows:
        return {"error": "not_indexed", "query": game_name}

    # 按 source_order 顺序分组
    source_order = config.get("source_order", ["wikipedia", "douban", "gamefaqs", "bilibili", "bangumi", "moegirl"])
    by_source: Dict[str, list] = {}
    for r in all_rows:
        by_source.setdefault(r[0], []).append(r)

    context_parts: List[str] = []

    def add_chunks(rows_list, budget_left):
        used = 0
        for r in rows_list:
            line = "[" + r[0] + "/" + r[1] + "] " + r[2]
            if used + len(line) > budget_left:
                break
            context_parts.append(line)
            used += len(line)
        return budget_left - used

    budget = total_budget
    for src in source_order:
        rows = by_source.pop(src, None)
        if not rows:
            continue
        budget = add_chunks(rows, budget)
    # 兜底
    for rows in by_source.values():
        budget = add_chunks(rows, budget)
    context = "\n\n".join(context_parts)

    # 热门人物提示
    hot_hint = ""
    try:
        hp_file = _hot_persons_file()
        if os.path.exists(hp_file):
            with open(hp_file, "r", encoding="utf-8") as f:
                hp_data = json.load(f)
            gk = game_name.lower()
            if gk in hp_data and hp_data[gk].get("hot_persons"):
                hps = hp_data[gk]["hot_persons"]
                hnames = ", ".join(
                    [p.get("name_cn") or p.get("name", "") for p in hps[:5]]
                )
                hot_hint = (
                    "【特别许可】本作品关联高热度人物/会社：" + hnames
                    + "。允许至多1道关于这些人物/会社的声优或制作事实题。\n"
                )
    except Exception:
        pass

    # 查分配额
    count_str = "4-6道"
    try:
        alloc_path = _allocation_file()
        if os.path.exists(alloc_path):
            with open(alloc_path, "r", encoding="utf-8") as f:
                alloc_list = json.load(f)
            alloc_list.sort(key=lambda a: a.get("hot", 0), reverse=True)
            seen_names = set()
            deduped_alloc = []
            for a in alloc_list:
                name = a["name"]
                if name not in seen_names:
                    deduped_alloc.append(a)
                    seen_names.add(name)
            alloc_map = {a["name"]: a["questions"] for a in deduped_alloc}
            target = alloc_map.get(game_name)
            if target:
                count_str = f"{target}道"
    except Exception:
        pass

    prompt = (
        "你是一位Galgame/视觉小说深度研究者。请根据以下多源资料，为《"
        + game_name + "》生成" + count_str + "高质量单选题。\n\n"
        "【核心要求】\n"
        "1. 题目必须聚焦于作品本体：剧情转折与伏笔、角色设定、心理动机、世界观设定细节、关键选择与后果等内容\n"
        "2. 严禁出现以下题型：发售年份、开发商名称、评分数字、声优歌手名字\n"
        + hot_hint
        + "3. 每题题干以《" + game_name + "》开头，保持独立语境，不要出现 根据豆瓣评测 这样的话，不能把你的出题思维链体现在题目中\n"
        "4. 请综合整合所有信息源的信息出题，跨源交叉验证事实\n"
        "5. 四个选项应有区分度，正确答案需从资料中可推理，错误选项需有迷惑性,长度要差不多,让不了解剧情和设定的玩家看不出来\n"
        "6. 题面和选项中严禁出现任何来源名称（如GameFAQs、Bangumi、萌娘百科、Wikipedia等），来源标注仅在解析中出现\n"
        "7. 难度分布硬性要求：6道题中至少2道\"难\"、最多2道\"易\"。\n"
        "   - \"难\"题标准：需要跨源综合推理才能得出答案（如角色隐藏动机的深层分析、多周目伏笔的串联解读、世界观隐喻的批判性理解），而非简单的事实记忆\n"
        "   - \"易\"题标准：熟悉该作品核心设定的玩家可以直觉回答\n"
        "   - 错误选项必须精心设计，让未深入理解剧情的玩家觉得合理\n\n"
        "资料：\n" + context + "\n\n"
        "返回JSON（不要markdown标记）：\n"
        '{"questions":[{"question":"题面","options":["A.","B.","C.","D."],'
        '"answer":"A","explanation":"解析（注明依据哪个来源）",'
        '"difficulty":"易/中/难","category":"剧情/角色/设定/动机"}]}\n\n'
        "要求：题面以《" + game_name + "》开头，4个选项，综合所有信息源出题。"
    )

    payload_dict = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": gen_cfg.get("max_tokens", 10000),
        "temperature": temperature,
    }
    reasoning_effort = gen_cfg.get("reasoning_effort", "")
    if reasoning_effort:
        payload_dict["reasoning_effort"] = reasoning_effort
    payload = json.dumps(payload_dict).encode()

    req = urllib.request.Request(api_endpoint, data=payload, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + api_key,
        "User-Agent": user_agent,
    })

    resp = json.loads(urllib.request.urlopen(req, timeout=120).read())
    content_raw = resp["choices"][0]["message"]["content"].strip()

    # DEBUG: log raw response
    _debug_path = os.path.join(get_work_dir(), "_last_generate_response.txt")
    with open(_debug_path, "w", encoding="utf-8") as _f:
        _f.write(content_raw)

    m = re.search(r"```(?:json)?\s*(.*?)\s*```", content_raw, re.DOTALL)
    if m:
        content_raw = m.group(1)

    # 使用 raw_decode 安全提取第一个完整 JSON 对象
    decoder = json.JSONDecoder()
    s = content_raw.find("{")
    if s >= 0:
        try:
            result, end = decoder.raw_decode(content_raw[s:])
        except json.JSONDecodeError as _je:
            truncated = content_raw[s:]
            open_brackets = 0
            open_braces = 0
            in_string = False
            escape = False
            for ch in truncated:
                if escape:
                    escape = False
                    continue
                if ch == '\\':
                    escape = True
                    continue
                if ch == '"':
                    in_string = not in_string
                    continue
                if in_string:
                    continue
                if ch == '{':
                    open_braces += 1
                elif ch == '}':
                    open_braces -= 1
                elif ch == '[':
                    open_brackets += 1
                elif ch == ']':
                    open_brackets -= 1
            repair = truncated.rstrip()
            if repair.endswith(','):
                repair = repair[:-1]
            repair += ']' * max(0, open_brackets)
            repair += '}' * max(0, open_braces)
            try:
                result = json.loads(repair)
            except json.JSONDecodeError:
                raise _je
    else:
        result = json.loads(content_raw)
    result["_game"] = game_name
    result["_sources_used"] = list(set(r[0] for r in all_rows))
    now = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
    for q in result.get("questions", []):
        q["created_at"] = now
        q["updated_at"] = now
    return result
