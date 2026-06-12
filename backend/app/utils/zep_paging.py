"""图谱分页读取工具 - Neo4j 适配版。

Neo4j 版本直接返回所有数据，不需要分页逻辑。
保留此模块以兼容外部调用。
"""

from __future__ import annotations

from typing import Any

from ..services.neo4j_store import get_neo4j_store


def fetch_all_nodes(
    client: Any = None,
    graph_id: str = "",
    page_size: int = 100,
    max_items: int = 2000,
    max_retries: int = 3,
    retry_delay: float = 2.0,
) -> list:
    """获取图谱所有节点（Neo4j 版本）"""
    store = get_neo4j_store()
    return store.get_all_nodes(graph_id, limit=max_items)


def fetch_all_edges(
    client: Any = None,
    graph_id: str = "",
    page_size: int = 100,
    max_retries: int = 3,
    retry_delay: float = 2.0,
) -> list:
    """获取图谱所有边（Neo4j 版本）"""
    store = get_neo4j_store()
    return store.get_all_edges(graph_id)