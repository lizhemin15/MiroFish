"""
Neo4j 本地图谱存储适配层
替代 Zep Cloud SDK，提供兼容的图谱操作接口

核心设计：
- 每个 MiroFish graph → Neo4j 数据库中的一个子图（通过 graph_id 标签区分）
- Entity → Node（带 Entity 标签 + 自定义类型标签）
- Edge → Relationship
- Episode → 文本节点，通过 LLM 提取实体和关系后存入
- 搜索 → Cypher 全文搜索 + LLM 语义理解
"""

import uuid
import time
import json
import re
import logging
from typing import Dict, Any, List, Optional, Callable
from dataclasses import dataclass, field
from datetime import datetime

from neo4j import GraphDatabase, Driver

from ..config import Config
from ..utils.llm_client import LLMClient

logger = logging.getLogger(__name__)


# ============================================================
# 兼容 Zep SDK 的数据结构
# ============================================================

@dataclass
class Neo4jNode:
    """兼容 Zep Node 对象"""
    uuid_: str
    name: str
    labels: List[str] = field(default_factory=list)
    summary: str = ""
    attributes: Dict[str, Any] = field(default_factory=dict)
    created_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "uuid": self.uuid_,
            "name": self.name,
            "labels": self.labels,
            "summary": self.summary,
            "attributes": self.attributes,
            "created_at": self.created_at,
        }


@dataclass
class Neo4jEdge:
    """兼容 Zep Edge 对象"""
    uuid_: str
    name: str = ""
    fact: str = ""
    fact_type: str = ""
    source_node_uuid: str = ""
    target_node_uuid: str = ""
    source_node_name: str = ""
    target_node_name: str = ""
    attributes: Dict[str, Any] = field(default_factory=dict)
    created_at: Optional[str] = None
    valid_at: Optional[str] = None
    invalid_at: Optional[str] = None
    expired_at: Optional[str] = None
    episodes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "uuid": self.uuid_,
            "name": self.name,
            "fact": self.fact,
            "fact_type": self.fact_type,
            "source_node_uuid": self.source_node_uuid,
            "target_node_uuid": self.target_node_uuid,
            "source_node_name": self.source_node_name,
            "target_node_name": self.target_node_name,
            "attributes": self.attributes,
            "created_at": self.created_at,
            "valid_at": self.valid_at,
            "invalid_at": self.invalid_at,
            "expired_at": self.expired_at,
            "episodes": self.episodes,
        }


@dataclass
class EpisodeResult:
    """兼容 Zep Episode 对象"""
    uuid_: str
    processed: bool = True  # Neo4j 即时处理


@dataclass
class SearchResult:
    """兼容 Zep 搜索结果"""
    edges: List[Neo4jEdge] = field(default_factory=list)
    nodes: List[Neo4jNode] = field(default_factory=list)


# ============================================================
# 实体提取 Prompt
# ============================================================

ENTITY_EXTRACTION_PROMPT = """你是一个知识图谱实体提取专家。从以下文本中提取所有实体和它们之间的关系。

## 已定义的实体类型：
{entity_types}

## 已定义的关系类型：
{edge_types}

## 文本内容：
{text}

## 输出格式（严格 JSON）：
{{
    "entities": [
        {{
            "name": "实体名称",
            "entity_type": "实体类型（必须是上面定义的类型之一）",
            "summary": "一句话描述",
            "attributes": {{"属性名": "属性值"}}
        }}
    ],
    "relationships": [
        {{
            "source": "源实体名称",
            "target": "目标实体名称",
            "type": "关系类型（必须是上面定义的类型之一）",
            "fact": "描述这个关系的事实"
        }}
    ]
}}

注意：
1. 实体类型和关系类型必须严格使用上面定义的类型名
2. 只提取文本中明确出现的实体和关系
3. 如果实体类型不在定义列表中，使用 Person 或 Organization 作为兜底
"""


# ============================================================
# Neo4j 图谱存储
# ============================================================

class Neo4jGraphStore:
    """Neo4j 图谱存储，提供兼容 Zep SDK 的接口"""

    def __init__(self, uri: str = None, user: str = None, password: str = None):
        self.uri = uri or Config.NEO4J_URI
        self.user = user or Config.NEO4J_USER
        self.password = password or Config.NEO4J_PASSWORD
        self.driver: Optional[Driver] = None
        self._llm_client: Optional[LLMClient] = None
        self._ontology_cache: Dict[str, Dict] = {}  # graph_id -> ontology

    @property
    def llm_client(self) -> LLMClient:
        if self._llm_client is None:
            self._llm_client = LLMClient()
        return self._llm_client

    def _get_driver(self) -> Driver:
        if self.driver is None:
            self.driver = GraphDatabase.driver(self.uri, auth=(self.user, self.password))
        return self.driver

    def close(self):
        if self.driver:
            self.driver.close()
            self.driver = None

    # ============================================================
    # Graph CRUD（兼容 Zep client.graph.*）
    # ============================================================

    def create_graph(self, graph_id: str, name: str, description: str = "") -> str:
        """创建图谱（兼容 client.graph.create）"""
        with self._get_driver().session() as session:
            session.run("""
                CREATE (g:Graph {
                    graph_id: $graph_id,
                    name: $name,
                    description: $description,
                    created_at: datetime()
                })
            """, graph_id=graph_id, name=name, description=description)
        logger.info(f"Neo4j graph created: {graph_id} ({name})")
        return graph_id

    def delete_graph(self, graph_id: str):
        """删除图谱及其所有节点和关系"""
        with self._get_driver().session() as session:
            # 删除该 graph 的所有节点和关系
            session.run("""
                MATCH (n {graph_id: $graph_id})
                DETACH DELETE n
            """, graph_id=graph_id)
            session.run("""
                MATCH ()-[r {graph_id: $graph_id}]->()
                DELETE r
            """, graph_id=graph_id)
            session.run("""
                MATCH (g:Graph {graph_id: $graph_id})
                DELETE g
            """, graph_id=graph_id)
        logger.info(f"Neo4j graph deleted: {graph_id}")

    def set_ontology(self, graph_id: str, ontology: Dict[str, Any]):
        """设置本体定义（兼容 client.graph.set_ontology）"""
        self._ontology_cache[graph_id] = ontology
        logger.info(f"Ontology cached for graph {graph_id}: "
                    f"{len(ontology.get('entity_types', []))} entity types, "
                    f"{len(ontology.get('edge_types', []))} edge types")

    def add_episodes(
        self,
        graph_id: str,
        episodes: List[Dict[str, str]],
        ontology: Dict[str, Any] = None
    ) -> List[EpisodeResult]:
        """
        添加文本片段并提取实体/关系（兼容 client.graph.add_batch）
        
        流程：LLM 提取实体和关系 → 存入 Neo4j
        """
        if ontology is None:
            ontology = self._ontology_cache.get(graph_id, {})

        entity_types = ontology.get("entity_types", [])
        edge_types = ontology.get("edge_types", [])

        results = []
        for ep in episodes:
            text = ep.get("data", ep.get("content", ""))
            if not text:
                continue

            ep_uuid = f"ep_{uuid.uuid4().hex[:12]}"
            
            # 用 LLM 提取实体和关系
            try:
                extracted = self._extract_entities(text, entity_types, edge_types)
                self._store_extracted(graph_id, extracted, ep_uuid)
            except Exception as e:
                logger.warning(f"Entity extraction failed for episode {ep_uuid}: {e}")
                # 即使提取失败也记录原始文本
                self._store_raw_text(graph_id, text, ep_uuid)

            results.append(EpisodeResult(uuid_=ep_uuid, processed=True))

        return results

    def add_single_episode(self, graph_id: str, text: str) -> EpisodeResult:
        """添加单个文本片段（兼容 client.graph.add）"""
        return self.add_episodes(graph_id, [{"data": text}])[0]

    def _extract_entities(
        self,
        text: str,
        entity_types: List[Dict],
        edge_types: List[Dict]
    ) -> Dict[str, Any]:
        """使用 LLM 从文本中提取实体和关系"""
        entity_type_names = [et["name"] for et in entity_types]
        edge_type_names = [et["name"] for et in edge_types]

        prompt = ENTITY_EXTRACTION_PROMPT.format(
            entity_types="\n".join(f"- {n}" for n in entity_type_names),
            edge_types="\n".join(f"- {n}" for n in edge_type_names),
            text=text[:8000]  # 限制长度
        )

        messages = [
            {"role": "system", "content": "你是一个知识图谱实体提取专家。只输出 JSON，不要其他内容。"},
            {"role": "user", "content": prompt}
        ]

        result = self.llm_client.chat_json(messages, temperature=0.1, max_tokens=4096)
        return result

    def _store_extracted(self, graph_id: str, extracted: Dict, episode_uuid: str):
        """将提取的实体和关系存入 Neo4j"""
        with self._get_driver().session() as session:
            # 存储实体
            for entity in extracted.get("entities", []):
                name = entity.get("name", "")
                entity_type = entity.get("entity_type", "Entity")
                summary = entity.get("summary", "")
                attrs = entity.get("attributes", {})
                
                node_uuid = f"node_{uuid.uuid4().hex[:12]}"
                
                session.run("""
                    MERGE (n:Entity {graph_id: $graph_id, name: $name})
                    ON CREATE SET 
                        n.uuid_ = $uuid,
                        n.summary = $summary,
                        n.attributes = $attrs,
                        n.created_at = datetime()
                    ON MATCH SET 
                        n.summary = CASE WHEN n.summary = '' OR n.summary IS NULL 
                                        THEN $summary ELSE n.summary END
                    WITH n
                    CALL apoc.create.addLabels(n, [$entity_type]) YIELD node
                    RETURN node
                """, graph_id=graph_id, name=name, uuid=node_uuid,
                     summary=summary, attrs=json.dumps(attrs, ensure_ascii=False),
                     entity_type=entity_type)

            # 存储关系
            for rel in extracted.get("relationships", []):
                source = rel.get("source", "")
                target = rel.get("target", "")
                rel_type_raw = rel.get("type", "RELATED_TO")
                fact = rel.get("fact", "")
                
                # Neo4j 关系类型只能包含字母数字和下划线
                rel_type = re.sub(r'[^a-zA-Z0-9_]', '_', rel_type_raw)
                if not rel_type:
                    rel_type = "RELATED_TO"
                
                edge_uuid = f"edge_{uuid.uuid4().hex[:12]}"
                
                session.run(f"""
                    MATCH (a:Entity {{graph_id: $graph_id, name: $source}})
                    MATCH (b:Entity {{graph_id: $graph_id, name: $target}})
                    MERGE (a)-[r:{rel_type}]->(b)
                    ON CREATE SET
                        r.uuid_ = $uuid,
                        r.fact = $fact,
                        r.graph_id = $graph_id,
                        r.created_at = datetime()
                """, graph_id=graph_id, source=source, target=target,
                     uuid=edge_uuid, fact=fact)

    def _store_raw_text(self, graph_id: str, text: str, episode_uuid: str):
        """存储原始文本（提取失败时的兜底）"""
        with self._get_driver().session() as session:
            session.run("""
                CREATE (e:Episode:RawText {
                    graph_id: $graph_id,
                    uuid_: $uuid,
                    content: $text,
                    created_at: datetime()
                })
            """, graph_id=graph_id, uuid=episode_uuid, text=text[:5000])

    # ============================================================
    # Node/Edge 查询（兼容 Zep client.graph.node.* / edge.*）
    # ============================================================

    def get_node(self, node_uuid: str) -> Optional[Neo4jNode]:
        """获取单个节点（兼容 client.graph.node.get）"""
        with self._get_driver().session() as session:
            result = session.run("""
                MATCH (n:Entity {uuid_: $uuid})
                RETURN n.uuid_ as uuid_, n.name as name, labels(n) as labels,
                       n.summary as summary, n.attributes as attributes,
                       toString(n.created_at) as created_at
            """, uuid=node_uuid)
            record = result.single()
            if not record:
                return None
            attrs = record["attributes"]
            if isinstance(attrs, str):
                attrs = json.loads(attrs)
            return Neo4jNode(
                uuid_=record["uuid_"],
                name=record["name"],
                labels=[l for l in record["labels"] if l != "Entity"],
                summary=record["summary"] or "",
                attributes=attrs or {},
                created_at=record["created_at"],
            )

    def get_entity_edges(self, node_uuid: str) -> List[Neo4jEdge]:
        """获取节点的所有边（兼容 client.graph.node.get_entity_edges）"""
        with self._get_driver().session() as session:
            result = session.run("""
                MATCH (n:Entity {uuid_: $uuid})-[r]-(m:Entity)
                RETURN r.uuid_ as uuid_, type(r) as name, r.fact as fact,
                       startNode(r).uuid_ as source_uuid, endNode(r).uuid_ as target_uuid,
                       startNode(r).name as source_name, endNode(r).name as target_name,
                       r.attributes as attributes, toString(r.created_at) as created_at
            """, uuid=node_uuid)
            edges = []
            for record in result:
                attrs = record["attributes"]
                if isinstance(attrs, str):
                    attrs = json.loads(attrs) if attrs else {}
                edges.append(Neo4jEdge(
                    uuid_=record["uuid_"],
                    name=record["name"],
                    fact=record["fact"] or "",
                    source_node_uuid=record["source_uuid"],
                    target_node_uuid=record["target_uuid"],
                    source_node_name=record["source_name"],
                    target_node_name=record["target_name"],
                    attributes=attrs or {},
                    created_at=record["created_at"],
                ))
            return edges

    def get_all_nodes(self, graph_id: str, limit: int = 2000, cursor: str = None) -> List[Neo4jNode]:
        """获取图谱所有节点（兼容 fetch_all_nodes）"""
        with self._get_driver().session() as session:
            result = session.run("""
                MATCH (n:Entity {graph_id: $graph_id})
                RETURN n.uuid_ as uuid_, n.name as name, labels(n) as labels,
                       n.summary as summary, n.attributes as attributes,
                       toString(n.created_at) as created_at
                ORDER BY n.name
                LIMIT $limit
            """, graph_id=graph_id, limit=limit)
            nodes = []
            for record in result:
                attrs = record["attributes"]
                if isinstance(attrs, str):
                    attrs = json.loads(attrs) if attrs else {}
                nodes.append(Neo4jNode(
                    uuid_=record["uuid_"],
                    name=record["name"],
                    labels=[l for l in record["labels"] if l not in ("Entity",)],
                    summary=record["summary"] or "",
                    attributes=attrs or {},
                    created_at=record["created_at"],
                ))
            return nodes

    def get_all_edges(self, graph_id: str, limit: int = 2000, cursor: str = None) -> List[Neo4jEdge]:
        """获取图谱所有边（兼容 fetch_all_edges）"""
        with self._get_driver().session() as session:
            result = session.run("""
                MATCH (a:Entity {graph_id: $graph_id})-[r]->(b:Entity {graph_id: $graph_id})
                RETURN r.uuid_ as uuid_, type(r) as name, r.fact as fact,
                       a.uuid_ as source_uuid, b.uuid_ as target_uuid,
                       a.name as source_name, b.name as target_name,
                       r.attributes as attributes, toString(r.created_at) as created_at
                LIMIT $limit
            """, graph_id=graph_id, limit=limit)
            edges = []
            for record in result:
                attrs = record["attributes"]
                if isinstance(attrs, str):
                    attrs = json.loads(attrs) if attrs else {}
                edges.append(Neo4jEdge(
                    uuid_=record["uuid_"],
                    name=record["name"],
                    fact=record["fact"] or "",
                    source_node_uuid=record["source_uuid"],
                    target_node_uuid=record["target_uuid"],
                    source_node_name=record["source_name"],
                    target_node_name=record["target_name"],
                    attributes=attrs or {},
                    created_at=record["created_at"],
                ))
            return edges

    # ============================================================
    # 搜索（兼容 client.graph.search）
    # ============================================================

    def search(
        self,
        graph_id: str,
        query: str,
        limit: int = 30,
        scope: str = "both",
        reranker: str = "rrf"
    ) -> SearchResult:
        """
        搜索图谱（兼容 client.graph.search）
        
        使用 Cypher CONTAINS 做基础文本匹配，结合 LLM 做语义理解
        """
        nodes = []
        edges = []

        with self._get_driver().session() as session:
            if scope in ("nodes", "both"):
                # 按名称和摘要搜索节点
                node_result = session.run("""
                    MATCH (n:Entity {graph_id: $graph_id})
                    WHERE n.name CONTAINS $query 
                       OR n.summary CONTAINS $query
                    RETURN n.uuid_ as uuid_, n.name as name, labels(n) as labels,
                           n.summary as summary, n.attributes as attributes,
                           toString(n.created_at) as created_at
                    LIMIT $limit
                """, graph_id=graph_id, query=query, limit=limit)
                for record in node_result:
                    attrs = record["attributes"]
                    if isinstance(attrs, str):
                        attrs = json.loads(attrs) if attrs else {}
                    nodes.append(Neo4jNode(
                        uuid_=record["uuid_"],
                        name=record["name"],
                        labels=[l for l in record["labels"] if l != "Entity"],
                        summary=record["summary"] or "",
                        attributes=attrs or {},
                        created_at=record["created_at"],
                    ))

            if scope in ("edges", "both"):
                # 按 fact 搜索边
                edge_result = session.run("""
                    MATCH (a:Entity {graph_id: $graph_id})-[r]->(b:Entity {graph_id: $graph_id})
                    WHERE r.fact CONTAINS $query
                    RETURN r.uuid_ as uuid_, type(r) as name, r.fact as fact,
                           a.uuid_ as source_uuid, b.uuid_ as target_uuid,
                           a.name as source_name, b.name as target_name,
                           r.attributes as attributes, toString(r.created_at) as created_at
                    LIMIT $limit
                """, graph_id=graph_id, query=query, limit=limit)
                for record in edge_result:
                    attrs = record["attributes"]
                    if isinstance(attrs, str):
                        attrs = json.loads(attrs) if attrs else {}
                    edges.append(Neo4jEdge(
                        uuid_=record["uuid_"],
                        name=record["name"],
                        fact=record["fact"] or "",
                        source_node_uuid=record["source_uuid"],
                        target_node_uuid=record["target_uuid"],
                        source_node_name=record["source_name"],
                        target_node_name=record["target_name"],
                        attributes=attrs or {},
                        created_at=record["created_at"],
                    ))

        return SearchResult(edges=edges, nodes=nodes)

    def get_graph_data(self, graph_id: str) -> Dict[str, Any]:
        """获取完整图谱数据（兼容 graph_builder.get_graph_data）"""
        nodes = self.get_all_nodes(graph_id)
        edges = self.get_all_edges(graph_id)

        entity_types = set()
        for node in nodes:
            for label in node.labels:
                if label not in ("Entity", "Node"):
                    entity_types.add(label)

        return {
            "graph_id": graph_id,
            "nodes": [n.to_dict() for n in nodes],
            "edges": [e.to_dict() for e in edges],
            "node_count": len(nodes),
            "edge_count": len(edges),
            "entity_types": list(entity_types),
        }


# ============================================================
# 全局单例
# ============================================================

_neo4j_store: Optional[Neo4jGraphStore] = None


def get_neo4j_store() -> Neo4jGraphStore:
    """获取 Neo4j 存储单例"""
    global _neo4j_store
    if _neo4j_store is None:
        _neo4j_store = Neo4jGraphStore()
    return _neo4j_store
