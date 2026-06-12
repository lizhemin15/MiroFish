# MiroFish 优化方案：纯 CLI + 批量 LLM + 轻量 Neo4j

**目标：** 把 MiroFish 图谱构建从 "381 次 LLM 调用 + 频繁崩溃" 优化为 "1 次 CLI 命令，几分钟完成，内存友好"

---

## 核心问题分析

| 瓶颈 | 现状 | 影响 |
|------|------|------|
| LLM 调用次数 | batch_size=3，408 chunks → **136 次调用** | 5-11 分钟，大量 token |
| Neo4j 内存 | JVM 512M heap + page cache 256M = 占用 774M | 宿主机 7.8G 不够用 |
| APOC 依赖 | `CALL apoc.create.addLabels` | 社区镜像没 APOC，报错 |
| 写入模式 | 每批逐条 `session.run` | 频繁连接/断开 |
| 前端耦合 | graph.py 线程模型 + Flask | 无法独立运行 |
| ZEP_API_KEY 残留 | graph.py 多处检查 ZEP_API_KEY | Neo4j 模式下不该存在 |

---

## 优化策略

### 1. 批量 LLM 调用（核心优化）
- **合并 10 批 → 1 次 LLM 调用**：409 chunks → ~41 次调用
- 每次 LLM 调 multiple chunks，返回该批所有 chunk 的实体/关系
- 预计总时间：41 × 3s ≈ **2 分钟**（vs 原来 10+ 分钟）

### 2. 批量 Neo4j 写入
- 用 `session.execute_write(tx_function)` 在单个事务中写入所有实体
- 大幅减少连接开销

### 3. 去掉 APOC
- `CALL apoc.create.addLabels(n, [$type])` → 原生 `SET n:\`${type}\``
- 不依赖任何插件

### 4. 纯 CLI 入口
- 新建 `backend/mirofish.py`，命令行直接调用
- 用法：`python mirofish.py build --file doc.pdf --name "项目名" --demand "需求描述"`
- 也支持 `python mirofish.py build --project-id proj_xxx`（重跑已有项目）

### 5. Neo4j 内存降至 256M
- heap: 256m, pagecache: 128m → 总共 ~400M
- 宿主机 2.8G available 足够

---

## 改动文件清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `backend/mirofish.py` | **新建** | CLI 入口，解析参数，编排流水线 |
| `backend/app/services/neo4j_store.py` | **重写** | 批量 LLM + 批量写入 + 去 APOC |
| `backend/app/services/graph_builder.py` | **适配** | 接口微调，适配新的批量方法 |
| `backend/app/api/graph.py` | **修复** | 去掉 ZEP_API_KEY 检查残留 |
| `.env` | 不用改 | 配置已就绪 |
| Neo4j 容器 | **重建** | 256M heap |

---

## CLI 接口设计

```bash
# 完整流程：文本 → 本体 → 图谱
python mirofish.py build \
  --file /path/to/doc.pdf \
  --name "项目名称" \
  --demand "模拟需求描述"

# 重跑已有项目
python mirofish.py build --project-id proj_aef6aac0a911

# 只看本体
python mirofish.py ontology --file doc.pdf --demand "..."

# 只看图谱（已有本体）
python mirofish.py graph --project-id proj_xxx

# 查询图谱
python mirofish.py query --graph-id mirofish_xxx --search "关键词"
```

输出带进度条（rich 库）+ 彩色日志。

---

## 批量 LLM 调用设计

```
输入: 10 个 chunks (每个 1400 chars)
↓
Prompt: "以下是 {n} 段文本，从每段中提取实体和关系..."
↓
LLM 返回:
{
  "results": [
    {"chunk_index": 0, "entities": [...], "relationships": [...]},
    {"chunk_index": 1, "entities": [...], "relationships": [...]},
    ...
  ]
}
↓
批量写入 Neo4j（单事务）
```

---

## 去 APOC 方案

```cypher
# 旧（需要 APOC 插件）
CALL apoc.create.addLabels(n, [$entity_type]) YIELD node

# 新（纯 Cypher）
SET n.`Person` = true, n:`Person`
// 用动态标签存储实体类型，查询时用 MATCH (n:Entity:`Person`)
```

---

## 验证步骤

1. `python mirofish.py build --project-id proj_aef6aac0a911` → should complete within 3-5 min
2. 检查 Neo4j 内存 < 500M
3. 检查图谱数据：节点和边的数量
4. 确认不再有 ZEP_API_KEY / APOC / OOM 错误

---

## 风险

- 批量 LLM 调用单次失败会影响 10 个 chunk，需要 retry 逻辑
- 动态 Cypher 标签可能影响 Neo4j 查询性能（对 MiroFish 规模没影响）
