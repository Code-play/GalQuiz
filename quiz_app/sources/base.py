# -*- coding: utf-8 -*-
"""Source plugin base classes — 工厂模式的抽象基类."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any


@dataclass
class Chunk:
    """抓取结果的最小单位。"""
    section: str
    text: str


class SourcePlugin(ABC):
    """所有信息源的抽象基类。

    新增源只需：
    1. 继承此类
    2. 设置 name / preferred_name_type
    3. 实现 fetch()
    4. 在模块底部调用 register()
    """

    # ── 必须覆盖 ──────────────────────────────────────

    @property
    @abstractmethod
    def name(self) -> str:
        """唯一标识符，对应 pipeline_config.json 中 sources 的 key。"""
        ...

    @abstractmethod
    def fetch(self, game_name: str, **ctx) -> List[Chunk]:
        """抓取数据，返回 chunk 列表。

        Args:
            game_name: 游戏名称（编排层已根据 preferred_name_type 选好 cn/orig/both）
            **ctx: 额外上下文，可能包含 db_path, config, user_agent 等
        """
        ...

    # ── 可选覆盖 ──────────────────────────────────────

    @property
    def display_name(self) -> str:
        """前端显示名，默认等于 name。"""
        return self.name

    @property
    def preferred_name_type(self) -> str:
        """编排层用哪个游戏名来搜索此源。

        - "cn"   → 中文名（Wikipedia、Bilibili、Douban）
        - "orig" → 原名/罗马字（GameFAQs）
        - "both" → 两者都试（Bangumi）
        """
        return "both"

    def setup(self, config: Optional[Dict[str, Any]] = None) -> None:
        """可选：初始化连接池、加载本地缓存等。首次 fetch 前调用一次。"""
        pass

    def teardown(self) -> None:
        """可选：清理资源（关闭连接等）。"""
        pass

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} name={self.name!r}>"
