"""
图谱构建服务
使用 Kuzu 本地存储 + 批量 LLM 实体提取
"""
import uuid
from typing import Dict, Any, List, Optional, Callable
from dataclasses import dataclass

from ..config import Config
from ..models.task import TaskManager, TaskStatus
from .text_processor import TextProcessor
from .kuzu_store import KuzuGraphStore, KuzuNode, KuzuEdge, EpisodeResult, get_kuzu_store
from ..utils.locale import t


@dataclass
class GraphInfo:
    graph_id: str
    node_count: int
    edge_count: int
    entity_types: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "graph_id": self.graph_id,
            "node_count": self.node_count,
            "edge_count": self.edge_count,
            "entity_types": self.entity_types,
        }


class GraphBuilderService:
    """图谱构建服务 — 使用 Kuzu 本地存储"""

    def __init__(self, api_key: Optional[str] = None):
        self.store = get_kuzu_store()
        self.task_manager = TaskManager()

    # ============================================================
    # 核心方法
    # ============================================================

    def create_graph(self, name: str) -> str:
        graph_id = f"mirofish_{uuid.uuid4().hex[:16]}"
        self.store.create_graph(graph_id=graph_id, name=name)
        return graph_id

    def set_ontology(self, graph_id: str, ontology: Dict[str, Any]):
        self.store.set_ontology(graph_id, ontology)

    def add_text_batches(
        self,
        graph_id: str,
        chunks: List[str],
        batch_size: int = 10,
        progress_callback: Optional[Callable] = None,
    ) -> List[str]:
        """
        批量添加文本块到图谱

        batch_size=10: 每 10 个 chunk 合并成 1 次 LLM 调用
        408 chunks → ~41 次 LLM 调用（vs 原来 136 次）
        """
        episode_uuids = []

        def _progress(msg: str, ratio: float):
            if progress_callback:
                progress_callback(msg, ratio)

        results = self.store.add_text_batches(
            graph_id, chunks, batch_size=batch_size, progress_callback=_progress
        )
        return [r.uuid_ for r in results]

    def get_graph_data(self, graph_id: str) -> Dict[str, Any]:
        return self.store.get_graph_data(graph_id)

    def get_stats(self, graph_id: str = None) -> Dict[str, Any]:
        return self.store.get_graph_stats()

    def delete_graph(self, graph_id: str):
        self.store.delete_graph(graph_id)

    def search(self, graph_id: str, query: str, limit: int = 20) -> List[Dict]:
        return self.store.search(graph_id, query, limit)

    def get_node(self, node_uuid: str):
        return self.store.get_node(node_uuid)

    def get_edge(self, edge_id: str):
        return self.store.get_edge(edge_id)
