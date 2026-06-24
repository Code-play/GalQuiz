# -*- coding: utf-8 -*-
"""Question review & scoring — verifies question correctness via LLM."""

import json
import os
import re
import sqlite3
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from ._state import _db_path, get_work_dir
from .config import load_config
from .db import _fts5_escape


def review_single_question(
    conn: sqlite3.Connection,
    game_name: str,
    q: dict,
    index: int,
    api_endpoint: str = "https://api.deepseek.com/chat/completions",
    api_key: str = "",
) -> tuple:
    """验证单道题目的正确性。Returns (index, review_dict)."""
    config = load_config()
    gen_cfg = config.get("generation", {})
    if not api_endpoint:
        api_endpoint = gen_cfg.get("api_endpoint", "https://api.deepseek.com/chat/completions")
    if not api_key:
        api_key = gen_cfg.get("api_key", "") or os.environ.get("PIPELINE_API_KEY", "")

    try:
        name_rows = conn.execute(
            "SELECT game_id FROM game_names WHERE display_name=? COLLATE NOCASE",
            (game_name,),
        ).fetchall()
        if name_rows:
            game_id = name_rows[0][0]
        else:
            like_rows = conn.execute(
                "SELECT game_id FROM game_names WHERE display_name LIKE ? LIMIT 1",
                (f"%{game_name}%",),
            ).fetchall()
            game_id = like_rows[0][0] if like_rows else game_name

        query = q.get("question", "")[:200]
        rows = conn.execute(
            "SELECT source, section, content FROM chunks WHERE game MATCH ? "
            "UNION "
            "SELECT source, section, content FROM chunks "
            "WHERE chunks MATCH ? LIMIT 15",
            (game_id, query),
        ).fetchall()
        if not rows:
            rows = conn.execute(
                "SELECT source, section, content FROM chunks "
                "WHERE game MATCH ? LIMIT 10",
                (game_id,),
            ).fetchall()

        context_parts = []
        for r in rows:
            context_parts.append("[" + r[0] + "/" + r[1] + "] " + r[2])
        context = "\n\n".join(context_parts)[:5000]

        prompt = (
            "你是Galgame/视觉小说内容审核专家。请根据以下RAG资料验证这道题的事实正确性。\n\n"
            "题目：\n" + q.get("question", "") + "\n\n"
            "选项：\n"
        )
        for opt in q.get("options", []):
            prompt += opt + "\n"
        prompt += "\n声称的正确答案：" + q.get("answer", "") + "\n"
        prompt += "声称的解析：" + q.get("explanation", "")[:500] + "\n\n"
        prompt += "RAG参考资料：\n" + context + "\n\n"
        prompt += "请返回JSON（不要markdown）：\n"
        prompt += (
            '{"verdict":"correct/incorrect/uncertain",'
            '"confidence":0.0-1.0,'
            '"correction":"如果错误，正确答案是什么",'
            '"reasoning":"判断依据（引用具体来源）}'
        )

        payload_dict = {
            "model": gen_cfg.get("model", "deepseek-v4-pro"),
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1024,
            "temperature": 0.1,
        }
        payload = json.dumps(payload_dict).encode()

        content_raw = ""
        for attempt in range(2):
            try:
                req = urllib.request.Request(api_endpoint, data=payload, headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + api_key,
                })
                resp = json.loads(urllib.request.urlopen(req, timeout=60).read())
                content_raw = resp["choices"][0]["message"]["content"].strip()
                if content_raw:
                    break
            except Exception:
                if attempt == 1:
                    raise
                time.sleep(1)

        m = re.search(r"`(?:json)?\s*(.*?)\s*`", content_raw, re.DOTALL)
        if m:
            content_raw = m.group(1)

        decoder = json.JSONDecoder()
        s = content_raw.find("{")
        if s >= 0:
            try:
                review, end = decoder.raw_decode(content_raw[s:])
            except json.JSONDecodeError:
                e = content_raw.rfind("}")
                if e > s:
                    review = json.loads(content_raw[s:e + 1])
                else:
                    raise
        else:
            review = json.loads(content_raw)
        review["_reviewed"] = True
        return (index, review)
    except Exception as e:
        return (
            index,
            {
                "verdict": "error",
                "confidence": 0,
                "reasoning": str(e),
                "_reviewed": True,
            },
        )


def _score_question_set(
    game_name: str,
    questions: list,
    results: dict,
    stats: dict,
    api_endpoint: str = "https://api.deepseek.com/chat/completions",
    api_key: str = "",
) -> dict:
    """对整组题目进行综合评分（满分10分）。"""
    if not api_key:
        return {"score": "N/A", "comment": "no API key"}

    config = load_config()
    gen_cfg = config.get("generation", {})

    q_summary_parts = []
    for i, q in enumerate(questions):
        r = results.get(i, {})
        q_summary_parts.append(
            f"Q{i+1}[{q.get('difficulty','?')}/{q.get('category','?')}] "
            f"{q.get('question','')[:60]}\n"
            f"  → {r.get('verdict','?')} (confidence:{r.get('confidence','?')})"
            + (" [注意:此为API解析错误，非事实错误]" if r.get('verdict') == 'error' else "")
        )
    q_summary = "\n".join(q_summary_parts)

    prompt = (
        f"你是Galgame答题游戏的质量评审专家。请对《{game_name}》的这组题目进行综合评分。\n\n"
        f"题目概况：\n{q_summary}\n\n"
        f"审查统计：共{stats['total']}题，"
        f"{stats['correct']}正确/{stats['incorrect']}错误/{stats['uncertain']}不确定"
        + (f"，{stats['total'] - stats['correct'] - stats['incorrect'] - stats['uncertain']}题因API问题未完成审查（标记为error，不代表事实错误）"
           if stats['total'] - stats['correct'] - stats['incorrect'] - stats['uncertain'] > 0 else "")
        + "\n\n"
        "请从以下维度评估（每项0-10分）：\n"
        "1. 事实正确性：答案是否准确可靠（基于审查结果）\n"
        "2. 难度分布：易/中/难比例是否合理，难题是否有深度、易题是否够基础\n"
        "3. 类别覆盖：是否覆盖剧情/角色/设定/动机等多个维度，有无偏科\n"
        "4. 选项设计：错误选项迷惑性如何，四个选项能否有效区分了解与不了解的玩家\n"
        "5. 综合可玩性：这组题目作为答题游戏的实际体验预估\n\n"
        "返回JSON（不要markdown，直接输出JSON不要先写分析）：\n"
        '{'
        '"score": 0-10的整数总分,'
        '"breakdown": {"正确性":X,"难度分布":X,"类别覆盖":X,"选项设计":X,"可玩性":X},'
        '"comment": "一句话总评（中文，20字内）"'
        '}'
    )

    try:
        payload_dict = {
            "model": gen_cfg.get("model", "deepseek-v4-pro"),
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1024,
            "temperature": 0.1,
        }
        payload = json.dumps(payload_dict).encode()

        req = urllib.request.Request(api_endpoint, data=payload, headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + api_key,
        })
        resp = json.loads(urllib.request.urlopen(req, timeout=60).read())
        msg = resp["choices"][0]["message"]
        content_raw = (msg.get("content") or "").strip()
        if not content_raw:
            content_raw = (msg.get("reasoning_content") or "").strip()

        _debug_path = os.path.join(get_work_dir(), "_last_score_response.txt")
        with open(_debug_path, "w", encoding="utf-8") as _f:
            _f.write(content_raw)

        decoder = json.JSONDecoder()
        s = content_raw.find("{")
        if s >= 0:
            try:
                result, end = decoder.raw_decode(content_raw[s:])
            except json.JSONDecodeError:
                truncated = content_raw[s:]
                open_braces = 0
                open_brackets = 0
                in_string = False
                escape = False
                for ch in truncated:
                    if escape:
                        escape = False
                        continue
                    if ch == '\\':
                        escape = True
                        continue
                    if ch == '"' and not in_string:
                        in_string = True
                        continue
                    if ch == '"' and in_string:
                        in_string = False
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
                repair = truncated.strip()
                if open_braces > 0:
                    repair += "}" * open_braces
                if open_brackets > 0:
                    repair += "]" * open_brackets
                result = json.loads(repair)
        else:
            result = json.loads(content_raw)
        return result
    except Exception as e:
        return {"score": "N/A", "comment": str(e)[:80], "_raw": content_raw[:200]}


def review_questions(
    input_file: str,
    output_file: Optional[str] = None,
    parallel: Optional[int] = None,
) -> Optional[dict]:
    """审查一个 JSON 文件中的所有题目。

    parallel: 并发数，None = 从 pipeline_config.json 读取 review_workers
    """
    if parallel is None:
        config = load_config()
        parallel = config.get("pipeline", {}).get("review_workers", 10)

    with open(input_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    game_name = data.get("_game", "")
    questions = data.get("questions", [])
    if not questions:
        print("No questions found in file.")
        return None

    print(
        f"Reviewing {len(questions)} questions for [{game_name}] "
        f"with {parallel} workers..."
    )

    check_conn = sqlite3.connect(_db_path())
    name_rows = check_conn.execute(
        "SELECT game_id FROM game_names WHERE display_name=? COLLATE NOCASE",
        (game_name,),
    ).fetchall()
    if name_rows:
        query_id = name_rows[0][0]
    else:
        like_rows = check_conn.execute(
            "SELECT game_id FROM game_names WHERE display_name LIKE ? LIMIT 1",
            (f"%{game_name}%",),
        ).fetchall()
        query_id = like_rows[0][0] if like_rows else game_name
    cnt = check_conn.execute(
        "SELECT COUNT(*) FROM chunks WHERE game MATCH ?",
        (_fts5_escape(query_id),),
    ).fetchone()[0]
    check_conn.close()
    if cnt == 0:
        print(f"Game [{game_name}] not indexed. Run build first.")
        return None

    config = load_config()
    gen_cfg = config.get("generation", {})
    api_endpoint = gen_cfg.get(
        "api_endpoint", "https://api.deepseek.com/chat/completions"
    )
    api_key = gen_cfg.get("api_key", "") or os.environ.get("PIPELINE_API_KEY", "")

    def _worker(args):
        q, idx = args
        conn = sqlite3.connect(_db_path())
        result = review_single_question(
            conn, game_name, q, idx,
            api_endpoint=api_endpoint, api_key=api_key,
        )
        conn.close()
        return result

    results = {}
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        futures = {
            pool.submit(_worker, (q, i)): i
            for i, q in enumerate(questions)
        }
        for future in as_completed(futures):
            idx, review = future.result()
            results[idx] = review
            v = review.get("verdict", "?")
            c = review.get("confidence", 0)
            bar = "#" * int(c * 5) + "." * (5 - int(c * 5))
            try:
                print(
                    f"  Q{idx+1}: {v:10s} [{bar}] "
                    f"{review.get('reasoning','')[:70]}"
                )
            except UnicodeEncodeError:
                print(f"  Q{idx+1}: {v:10s} [{bar}]")

    for i, q in enumerate(questions):
        if i in results:
            q["_review"] = results[i]

    data["_reviewed"] = True
    stats = {
        "total": len(questions),
        "correct": sum(
            1 for r in results.values() if r.get("verdict") == "correct"
        ),
        "incorrect": sum(
            1 for r in results.values() if r.get("verdict") == "incorrect"
        ),
        "uncertain": sum(
            1 for r in results.values() if r.get("verdict") == "uncertain"
        ),
    }
    data["_review_stats"] = stats

    score_result = _score_question_set(
        game_name, questions, results, stats,
        api_endpoint=api_endpoint, api_key=api_key,
    )
    data["_overall_score"] = score_result

    out_path = output_file or input_file.replace(".json", "_reviewed.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(
        f"\nDone. {stats['correct']} correct, "
        f"{stats['incorrect']} incorrect, {stats['uncertain']} uncertain"
    )
    sc = score_result.get("score", "?")
    sc_comment = score_result.get("comment", "")[:80]
    print(f"Overall score: {sc}/10 — {sc_comment}")
    print(f"Saved: {out_path}")
    return data
