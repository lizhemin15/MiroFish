"""
Kuzu 图谱存储 — 嵌入式图数据库 + 批量 LLM 实体提取

替代 Neo4j + Zep Cloud，内存从 700M 降到 ~65M
"""
import json
import re
import uuid
import logging
from typing import Dict, Any, List, Optional
from pathlib import Path

import kuzu

from ..config import Config
from ..utils.llm_client import LLMClient

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).parent.parent.parent / "data" / "kuzu_graph"

# ============================================================
# 批量实体提取 Prompt（一个 LLM 调用处理多个 chunks）
# ============================================================

BATCH_EXTRACTION_PROMPT = """你是一个知识图谱实体提取专家。以下有 {chunk_count} 段文本，请从每段中提取实体和关系。

## 实体类型（只能使用以下类型）：
{entity_types}

## 关系类型（只能使用以下类型）：
{edge_types}

## 文本段：
{chunks_text}

## 输出格式（严格 JSON）：
{{
    "results": [
        {{
            "chunk_index": 0,
            "entities": [
                {{"name": "实体名称", "entity_type": "类型", "summary": "一句话描述", "attributes": {{}} }}
            ],
            "relationships": [
                {{"source": "源实体", "target": "目标实体", "type": "关系类型", "fact": "事实描述"}}
            ]
        }}
    ]
}}

注意：
1. entity_type 和 type 必须使用上面定义的类型
2. 如果类型不匹配，用最接近的类型
3. 没有合适类型时 entity_type 用 "Entity"，type 用 "RELATED_TO"
4. 只提取文本中明确出现的实体和关系
"""


# ============================================================
# Kuzu 图谱存储
# ============================================================

class KuzuNode:
    def __init__(self, uuid_: str, name: str, labels: List[str], summary: str, graph_id: str):
        self.uuid_ = uuid_
        self.name = name
        self.labels = labels  # e.g. ["Entity", "Person"]
        self.summary = summary
        self.graph_id = graph_id

    def to_dict(self):
        return {
            "uuid_": self.uuid_,
            "name": self.name,
            "labels": self.labels,
            "summary": self.summary,
            "graph_id": self.graph_id,
        }


class KuzuEdge:
    def __init__(self, uuid_: str, source_label: str, target_label: str,
                 type_: str, fact: str, graph_id: str):
        self.uuid_ = uuid_
        self.source_label = source_label
        self.target_label = target_label
        self.type_ = type_
        self.fact = fact
        self.graph_id = graph_id

    def to_dict(self):
        return {
            "uuid_": self.uuid_,
            "source_label": self.source_label,
            "target_label": self.target_label,
            "type_": self.type_,
            "fact": self.fact,
            "graph_id": self.graph_id,
        }


class EpisodeResult:
    def __init__(self, uuid_: str, processed: bool = True):
        self.uuid_ = uuid_
        self.processed = processed


class KuzuGraphStore:
    """Kuzu 图谱存储，兼容 Neo4j/Zep SDK 接口"""

    def __init__(self, db_path: str = None):
        self.db_path = db_path or str(DB_PATH)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._db = kuzu.Database(self.db_path)
        self._conn = kuzu.Connection(self._db)
        self._llm_client: Optional[LLMClient] = None
        self._ontology_cache: Dict[str, Dict] = {}

        self._init_schema()

    def _init_schema(self):
        """初始化 Kuzu schema"""
        try:
            self._conn.execute(
                "CREATE NODE TABLE Entity("
                "id STRING, graph_id STRING, name STRING, "
                "entity_type STRING, summary STRING, attrs STRING, "
                "PRIMARY KEY(id))"
            )
        except Exception:
            pass  # 表已存在

        try:
            self._conn.execute(
                "CREATE REL TABLE RELATED("
                "FROM Entity TO Entity, "
                "rel_type STRING, fact STRING, graph_id STRING)"
            )
        except Exception:
            pass

    @property
    def llm_client(self) -> LLMClient:
        if self._llm_client is None:
            self._llm_client = LLMClient()
        return self._llm_client

    # ============================================================
    # 图谱 CRUD（兼容旧接口）
    # ============================================================

    def create_graph(self, graph_id: str, name: str, description: str = "") -> str:
        logger.info(f"Kuzu graph created: {graph_id} ({name})")
        return graph_id

    def delete_graph(self, graph_id: str):
        self._conn.execute(f"MATCH (e:Entity {{graph_id: '{graph_id}'}}) DETACH DELETE e")
        logger.info(f"Graph deleted: {graph_id}")

    def get_graph_data(self, graph_id: str) -> Dict[str, Any]:
        """获取图谱的节点和边"""
        nodes = []
        edges = []

        result = self._conn.execute(
            f"MATCH (e:Entity) WHERE e.graph_id = '{graph_id}' RETURN e.id, e.name, e.entity_type, e.summary"
        )
        while result.has_next():
            row = result.get_next()
            nodes.append({
                "uuid_": row[0],
                "name": row[1],
                "labels": ["Entity", row[2]],
                "summary": row[3],
                "graph_id": graph_id,
            })

        result = self._conn.execute(
            f"MATCH (a:Entity)-[r:RELATED]->(b:Entity) "
            f"WHERE r.graph_id = '{graph_id}' "
            f"RETURN a.name, b.name, r.rel_type, r.fact"
        )
        while result.has_next():
            row = result.get_next()
            edges.append({
                "source_label": row[0],
                "target_label": row[1],
                "type_": row[2],
                "fact": row[3],
                "graph_id": graph_id,
            })

        return {"nodes": nodes, "edges": edges}

    def get_graph_stats(self) -> Dict[str, Any]:
        r1 = self._conn.execute("MATCH (e:Entity) RETURN count(e) as c")
        node_count = r1.get_next()[0]
        r2 = self._conn.execute("MATCH ()-[r:RELATED]->() RETURN count(r) as c")
        edge_count = r2.get_next()[0]
        return {"total_nodes": node_count, "total_edges": edge_count, "total_graphs": 0}

    def set_ontology(self, graph_id: str, ontology: Dict[str, Any]):
        self._ontology_cache[graph_id] = ontology
        logger.info(f"Ontology cached: {len(ontology.get('entity_types', []))} types")

    # ============================================================
    # 批量实体提取 + 写入（核心优化）
    # ============================================================

    def add_text_batches(
        self,
        graph_id: str,
        chunks: List[str],
        batch_size: int = 10,  # 每批 10 个 chunk 合并成 1 次 LLM 调用
        ontology: Dict[str, Any] = None,
        progress_callback=None,
    ) -> List[EpisodeResult]:
        """
        批量处理文本块：批量 LLM 提取 + 批量 Kuzu 写入

        关键优化：batch_size=10 意味着 408 chunks → ~41 次 LLM 调用（vs 原来 136 次）
        """
        if ontology is None:
            ontology = self._ontology_cache.get(graph_id, {})

        entity_types = ontology.get("entity_types", [])
        edge_types = ontology.get("edge_types", [])
        entity_type_names = [et["name"] for et in entity_types]
        edge_type_names = [et["name"] for et in edge_types]

        results = []
        total = len(chunks)
        total_batches = (total + batch_size - 1) // batch_size

        for batch_idx in range(0, total, batch_size):
            batch_chunks = chunks[batch_idx:batch_idx + batch_size]
            batch_num = batch_idx // batch_size + 1

            if progress_callback:
                progress_callback(
                    f"LLM 提取实体 {batch_num}/{total_batches} ({len(batch_chunks)} 段文本)...",
                    min(1.0, (batch_idx + len(batch_chunks)) / total),
                )

            # 合并多个 chunk → 1 次 LLM 调用
            extracted_list = self._batch_extract(batch_chunks, entity_type_names, edge_type_names)

            # 批量为每个 chunk 写入 Kuzu
            for ci, chunk in enumerate(batch_chunks):
                ep_uuid = f"ep_{uuid.uuid4().hex[:12]}"

                # 找到对应 chunk 的提取结果
                chunk_extracted = {"entities": [], "relationships": []}
                for result_item in extracted_list:
                    if result_item.get("chunk_index") == ci:
                        chunk_extracted = result_item
                        break

                try:
                    self._store_batch(graph_id, chunk_extracted, ep_uuid)
                except Exception as e:
                    logger.warning(f"Store failed for {ep_uuid}: {e}")

                results.append(EpisodeResult(uuid_=ep_uuid, processed=True))

        logger.info(f"Batch extraction done: {total} chunks → {total_batches} LLM calls, "
                     f"{len(results)} episodes")
        return results

    def _batch_extract(
        self, chunks: List[str], entity_names: List[str], edge_names: List[str]
    ) -> List[Dict]:
        """一次 LLM 调用提取多个 chunk 的实体"""
        # 构建 chunk 文本
        chunks_text = "\n\n---\n\n".join(
            f"[Chunk {i}]\n{c[:3000]}"  # 截断长文本
            for i, c in enumerate(chunks)
        )

        prompt = BATCH_EXTRACTION_PROMPT.format(
            chunk_count=len(chunks),
            entity_types="\n".join(f"- {n}" for n in entity_names),
            edge_types="\n".join(f"- {n}" for n in edge_names),
            chunks_text=chunks_text,
        )

        messages = [
            {"role": "system", "content": "你是一个知识图谱实体提取专家。只输出 JSON。"},
            {"role": "user", "content": prompt},
        ]

        try:
            result = self.llm_client.chat_json(messages, temperature=0.1, max_tokens=8192)
            return result.get("results", [])
        except Exception as e:
            logger.warning(f"Batch extraction failed: {e}, falling back to empty results")
            return [{"chunk_index": i, "entities": [], "relationships": []}
                    for i in range(len(chunks))]

    def _store_batch(self, graph_id: str, extracted: Dict, episode_uuid: str):
        """将一批提取结果写入 Kuzu"""
        entities = extracted.get("entities", [])
        relationships = extracted.get("relationships", [])

        # 批量插入实体（Kuzu CREATE 要求提供 PRIMARY KEY id）
        for entity in entities:
            name = entity.get("name", "")
            entity_type = entity.get("entity_type", "Entity")
            summary = entity.get("summary", "")
            attrs = json.dumps(entity.get("attributes", {}), ensure_ascii=False)

            node_id = f"n_{uuid.uuid4().hex[:12]}"

            # Kuzu: 先查是否存在同名同 graph 的节点
            check = self._conn.execute(
                "MATCH (e:Entity) WHERE e.name = $name AND e.graph_id = $graph_id RETURN e.id",
                {"name": name, "graph_id": graph_id},
            )
            if check.has_next():
                # 已存在，更新
                existing_id = check.get_next()[0]
                self._conn.execute(
                    "MATCH (e:Entity) WHERE e.id = $id "
                    "SET e.summary = $summary, e.entity_type = $type, e.attrs = $attrs",
                    {"id": str(existing_id), "summary": summary, "type": entity_type, "attrs": attrs},
                )
            else:
                # 新建
                self._conn.execute(
                    "CREATE (e:Entity {id: $id, graph_id: $graph_id, name: $name, "
                    "entity_type: $type, summary: $summary, attrs: $attrs})",
                    {"id": node_id, "graph_id": graph_id, "name": name,
                     "type": entity_type, "summary": summary, "attrs": attrs},
                )

        # 批量插入关系
        for rel in relationships:
            source = rel.get("source", "")
            target = rel.get("target", "")
            rel_type_raw = rel.get("type", "RELATED_TO")
            fact = rel.get("fact", "")

            rel_type = re.sub(r'[^a-zA-Z0-9_]', '_', rel_type_raw)
            if not rel_type:
                rel_type = "RELATED_TO"

            cypher = (
                f"MATCH (a:Entity {{name: $source, graph_id: $graph_id}}), "
                f"(b:Entity {{name: $target, graph_id: $graph_id}}) "
                f"MERGE (a)-[r:RELATED {{rel_type: $rel_type, graph_id: $graph_id}}]->(b) "
                f"ON CREATE SET r.fact = $fact"
            )
            try:
                self._conn.execute(cypher, {
                    "source": source, "target": target,
                    "graph_id": graph_id, "rel_type": rel_type, "fact": fact,
                })
            except Exception as e:
                logger.debug(f"Relationship create failed ({source}->{target}): {e}")

    # ============================================================
    # 搜索
    # ============================================================

    def search(self, graph_id: str, query: str, limit: int = 20) -> List[Dict]:
        """关键词搜索实体"""
        result = self._conn.execute(
            f"MATCH (e:Entity) "
            f"WHERE e.graph_id = '{graph_id}' AND "
            f"(contains(lower(e.name), lower('{query}')) OR "
            f"contains(lower(e.summary), lower('{query}'))) "
            f"RETURN e.id, e.name, e.entity_type, e.summary LIMIT {limit}"
        )
        results = []
        while result.has_next():
            row = result.get_next()
            results.append({
                "uuid_": row[0], "name": row[1],
                "entity_type": row[2], "summary": row[3],
            })
        return results

    def get_node(self, node_uuid: str) -> Optional[Dict]:
        result = self._conn.execute(
            f"MATCH (e:Entity {{id: '{node_uuid}'}}) "
            f"RETURN e.id, e.name, e.entity_type, e.summary"
        )
        if result.has_next():
            row = result.get_next()
            return {"uuid_": row[0], "name": row[1], "entity_type": row[2], "summary": row[3]}
        return None

    def get_edge(self, edge_id: str) -> Optional[Dict]:
        return None  # Kuzu 的 REL 没有显式 ID

    def fetch_all_nodes(self, graph_id: str, offset: int = 0, limit: int = 100) -> List[Dict]:
        result = self._conn.execute(
            f"MATCH (e:Entity {{graph_id: '{graph_id}'}}) "
            f"RETURN e.id, e.name, e.entity_type, e.summary "
            f"SKIP {offset} LIMIT {limit}"
        )
        nodes = []
        while result.has_next():
            row = result.get_next()
            nodes.append({"uuid_": row[0], "name": row[1], "entity_type": row[2], "summary": row[3]})
        return nodes

    def fetch_all_edges(self, graph_id: str, offset: int = 0, limit: int = 100) -> List[Dict]:
        result = self._conn.execute(
            f"MATCH (a:Entity)-[r:RELATED]->(b:Entity) "
            f"WHERE r.graph_id = '{graph_id}' "
            f"RETURN a.name, b.name, r.rel_type, r.fact "
            f"SKIP {offset} LIMIT {limit}"
        )
        edges = []
        while result.has_next():
            row = result.get_next()
            edges.append({"source_label": row[0], "target_label": row[1],
                          "type_": row[2], "fact": row[3]})
        return edges

    def list_graphs(self) -> List[str]:
        result = self._conn.execute(
            "MATCH (e:Entity) RETURN DISTINCT e.graph_id as gid"
        )
        return [row[0] for row in result if result.has_next() or not row[0]]

    def add_episodes(
        self, graph_id: str, episodes: List[Dict], ontology: Dict = None
    ) -> List[EpisodeResult]:
        """兼容旧接口：单批 episode 添加（用于 graph_builder 兼容）"""
        texts = [ep.get("data", ep.get("content", "")) for ep in episodes]
        return self.add_text_batches(graph_id, texts, batch_size=len(texts), ontology=ontology)

    def add_single_episode(self, graph_id: str, text: str) -> EpisodeResult:
        return self.add_episodes(graph_id, [{"data": text}])[0]

    def get_graph(self, graph_id: str) -> Optional[Dict]:
        data = self.get_graph_data(graph_id)
        if data["nodes"] or data["edges"]:
            return {"graph_id": graph_id, **data}
        return None

    def close(self):
        pass  # Kuzu 自动管理


# ============================================================
# 单例
# ============================================================

_store_instance: Optional[KuzuGraphStore] = None


def get_kuzu_store() -> KuzuGraphStore:
    global _store_instance
    if _store_instance is None:
        _store_instance = KuzuGraphStore()
    return _store_instance
