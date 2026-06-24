# -*- coding: utf-8 -*-
"""
Source plugin registry — 工厂模式核心。

自动发现 sources/ 目录下所有 SourcePlugin 子类并注册。
新增源只需在此目录创建文件，无需修改任何现有代码。

Usage:
    from sources import get, list_all, list_enabled

    wiki = get("wikipedia")
    chunks = wiki.fetch("CLANNAD")

    for plugin in list_enabled(config):
        chunks = plugin.fetch(game_name)
"""

import os
import importlib
import pkgutil
from typing import Dict, List, Optional, Any

from .base import SourcePlugin, Chunk

# ── 全局注册表 ────────────────────────────────────────────

_registry: Dict[str, SourcePlugin] = {}


def register(plugin: SourcePlugin) -> None:
    """注册一个源插件。每个源文件在模块底部调用此函数。"""
    if plugin.name in _registry:
        # 同名源：后者覆盖前者（允许热修补）
        pass
    _registry[plugin.name] = plugin


def get(name: str) -> Optional[SourcePlugin]:
    """按名称获取源插件。"""
    return _registry.get(name)


def list_all() -> List[SourcePlugin]:
    """返回所有已注册的源（含未启用的）。"""
    return list(_registry.values())


def list_enabled(config: Optional[Dict[str, Any]] = None) -> List[SourcePlugin]:
    """根据 pipeline_config.json 的 sources 节过滤已启用的源。

    如果 config 为 None 或没有 sources 节，返回全部。
    """
    if not config:
        return list_all()

    sources_cfg = config.get("sources", {})
    if not sources_cfg:
        return list_all()

    enabled = []
    for plugin in _registry.values():
        src_cfg = sources_cfg.get(plugin.name, {})
        if src_cfg.get("enabled", True):
            enabled.append(plugin)
    return enabled


def setup_all(config: Optional[Dict[str, Any]] = None) -> None:
    """初始化所有已启用源的 setup()。"""
    for plugin in list_enabled(config):
        try:
            plugin.setup(config)
        except Exception as e:
            print(f"[sources] setup failed for {plugin.name}: {e}")


def teardown_all() -> None:
    """清理所有已注册源。"""
    for plugin in _registry.values():
        try:
            plugin.teardown()
        except Exception as e:
            print(f"[sources] teardown failed for {plugin.name}: {e}")


def _discover() -> None:
    """自动导入 sources/ 下所有 .py 模块，触发各模块底部的 register()。"""
    package_dir = os.path.dirname(os.path.abspath(__file__))
    for _, module_name, _ in pkgutil.iter_modules([package_dir]):
        if module_name in ("base",):
            continue
        try:
            importlib.import_module(f".{module_name}", package=__package__)
        except Exception as e:
            print(f"[sources] failed to load '{module_name}': {e}")


# ── 包加载时自动发现 ──────────────────────────────────────
_discover()
