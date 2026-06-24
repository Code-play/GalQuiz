# -*- coding: utf-8 -*-
"""共享工具函数."""

import re
from typing import List
from .base import Chunk


def chunk_wiki_text(text: str, max_chunk: int = 800) -> List[Chunk]:
    """将 Wiki/百科格式的文本按段落和章节切分成 Chunk 列表。

    章节标题识别支持两种格式：
    - Wiki 标记: ``== 标题 ==``
    - 中文维基 HTML 剥离后: ``标题[编辑]``
    """
    chunks: List[Chunk] = []
    # 匹配 wiki 标记 == XX == 或 中文维基剥离后的 "标题编辑"
    _section_split = re.compile(
        r"(\n==+\s*[^=]+\s*==+\n|\n[^\n]{1,80}编辑\]?\n)",
    )
    _wiki_heading = re.compile(r"\n==+\s*[^=]+\s*==+\n")
    _zhwiki_heading = re.compile(r"^(.+?)编辑\]?\s*$")

    # 前置 \n 确保首个标题也能被匹配
    sections = _section_split.split("\n" + text)
    section = ""
    for part in sections:
        if _wiki_heading.match(part):
            section = part.strip("\n= ").strip()
        elif _zhwiki_heading.match(part.strip()):
            section = _zhwiki_heading.match(part.strip()).group(1).strip()
        else:
            for para in [p.strip() for p in part.split("\n\n") if p.strip()]:
                # 跳过孤立的中文维基章节标题行（已在上层捕获为 section）
                if _zhwiki_heading.match(para):
                    continue
                if len(para) < 30:
                    continue
                if len(para) > max_chunk:
                    buf = ""
                    for s in re.split(r"(?<=[.。！？])", para):
                        if len(buf) + len(s) > max_chunk and buf:
                            chunks.append(Chunk(section=section, text=buf.strip()))
                            buf = s
                        else:
                            buf += s
                    if buf.strip():
                        chunks.append(Chunk(section=section, text=buf.strip()))
                else:
                    chunks.append(Chunk(section=section, text=para))
    return chunks
