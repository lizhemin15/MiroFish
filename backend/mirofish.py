#!/usr/bin/env python3
"""
MiroFish CLI — 纯命令行图谱构建工具

用法:
    # 完整流程：文件 → 本体 → 图谱
    python mirofish.py build --file doc.pdf --name "项目名" --demand "需求"

    # 重跑已有项目
    python mirofish.py build --project-id proj_xxx

    # 只生成本体
    python mirofish.py ontology --file doc.pdf --demand "需求"

    # 查询图谱
    python mirofish.py query --graph-id mirofish_xxx --search "关键词"

    # 查看统计
    python mirofish.py stats
"""
import sys
import os
import argparse
import time
import traceback
import uuid as _uuid
from pathlib import Path

# 确保 backend 在 path 中
sys.path.insert(0, str(Path(__file__).parent))

from app.config import Config
from app.services.text_processor import TextProcessor
from app.services.kuzu_store import get_kuzu_store, KuzuGraphStore
from app.services.graph_builder import GraphBuilderService
from app.utils.llm_client import LLMClient
from app.models.project import ProjectManager, ProjectStatus, Project


# ============================================================
# 辅助函数
# ============================================================

def print_header(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


def print_step(step: str, status: str = "..."):
    print(f"  [{status}] {step}")


def print_result(key: str, value):
    print(f"  📊 {key}: {value}")


def extract_text(file_path: str) -> str:
    """从文件中提取文本"""
    ext = Path(file_path).suffix.lower()

    if ext == '.txt' or ext == '.md':
        return Path(file_path).read_text(encoding='utf-8')
    elif ext == '.pdf':
        try:
            import PyPDF2
            reader = PyPDF2.PdfReader(file_path)
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except ImportError:
            try:
                import pdfplumber
                with pdfplumber.open(file_path) as pdf:
                    return "\n".join(page.extract_text() or "" for page in pdf.pages)
            except ImportError:
                raise ImportError("需要 PyPDF2 或 pdfplumber 来读取 PDF。pip install PyPDF2")
    elif ext == '.json':
        import json
        data = json.loads(Path(file_path).read_text())
        if isinstance(data, str):
            return data
        return json.dumps(data, ensure_ascii=False, indent=2)
    else:
        return Path(file_path).read_text(encoding='utf-8')


def generate_ontology(text: str, demand: str, llm: LLMClient) -> dict:
    """用 LLM 生成本体定义"""
    prompt = """你是一个群体智能模拟系统的本体设计师。请根据以下模拟需求设计知识图谱本体。

## 模拟需求
{demand}

## 参考文本（前 5000 字符）
{text}

## 任务
设计实体类型和关系类型，用于构建群体智能模拟的知识图谱。

输出 JSON 格式：
{{
    "entity_types": [
        {{"name": "类型名", "description": "描述"}}
    ],
    "edge_types": [
        {{"name": "关系名", "description": "描述"}}
    ]
}}

要求：
1. 5-10 个实体类型
2. 5-10 个关系类型
3. 类型名用英文 PascalCase
""".format(demand=demand, text=text[:5000])

    messages = [
        {"role": "system", "content": "你是一个知识图谱本体设计专家。只输出 JSON。"},
        {"role": "user", "content": prompt},
    ]
    return llm.chat_json(messages, temperature=0.3, max_tokens=4096)


# ============================================================
# 命令实现
# ============================================================

def cmd_build(args):
    """完整构建流程：文本 → 本体 → 图谱"""
    t0 = time.time()

    if args.project_id:
        # 重跑已有项目
        project = ProjectManager.get_project(args.project_id)
        if not project:
            print(f"❌ 项目 {args.project_id} 不存在")
            return 1
        text = extract_text(project.file_path) if project.file_path else project.extracted_text
        demand = project.demand
        name = project.name
        print_header(f"重跑项目: {name} ({args.project_id})")
    else:
        if not args.file or not args.demand:
            print("❌ 需要 --file 和 --demand 参数，或使用 --project-id")
            return 1
        print_header(f"构建图谱: {args.name or 'Unnamed Project'}")
        print_step("读取文件", "OK")
        text = extract_text(args.file)
        print(f"      文件大小: {len(text):,} 字符")

        name = args.name or "Unnamed Project"
        demand = args.demand
        project_id = f"proj_{_uuid.uuid4().hex[:12]}"

    # Phase 1: 分块
    print_step("文本分块", "OK")
    chunks = TextProcessor.split_text(text, chunk_size=1400, overlap=200)
    print(f"      分块数: {len(chunks)}")

    # Phase 2: 生成本体
    print_step("LLM 生成本体定义...")
    llm = LLMClient()
    ontology = generate_ontology(text, demand, llm)
    n_entities = len(ontology.get("entity_types", []))
    n_edges = len(ontology.get("edge_types", []))
    print(f"      ✅ {n_entities} 实体类型, {n_edges} 关系类型")

    # Phase 3: 构建图谱
    print_step("初始化 Kuzu 存储", "OK")
    builder = GraphBuilderService()
    store = get_kuzu_store()

    print_step("创建图谱", "OK")
    graph_id = builder.create_graph(name=name)
    print(f"      Graph ID: {graph_id}")

    print_step("设置本体", "OK")
    builder.set_ontology(graph_id, ontology)

    print_step(f"批量提取实体 ({len(chunks)} chunks, batch_size={args.batch_size})")

    def progress(msg, ratio):
        pct = int(ratio * 100)
        bar = "█" * (pct // 5) + "░" * (20 - pct // 5)
        print(f"\r      [{bar}] {pct:3d}%  {msg}", end="", flush=True)

    episode_uuids = builder.add_text_batches(
        graph_id, chunks,
        batch_size=args.batch_size,
        progress_callback=progress,
    )
    print()  # newline after progress

    # Phase 4: 统计
    print_step("获取图谱数据", "OK")
    data = store.get_graph_data(graph_id)
    node_count = len(data["nodes"])
    edge_count = len(data["edges"])

    elapsed = time.time() - t0
    print(f"\n{'='*60}")
    print(f"  ✅ 构建完成！")
    print(f"{'='*60}")
    print_result("Graph ID", graph_id)
    print_result("节点数", node_count)
    print_result("关系数", edge_count)
    print_result("LLM 调用次数", f"{(len(chunks) + args.batch_size - 1) // args.batch_size} + 1 (本体)")
    print_result("总耗时", f"{elapsed:.1f}s")

    # 输出 JSON 结果（方便程序化使用）
    if args.json:
        import json as _json
        print(f"\n## JSON_OUTPUT ##")
        print(_json.dumps({
            "graph_id": graph_id,
            "node_count": node_count,
            "edge_count": edge_count,
            "elapsed_seconds": round(elapsed, 1),
            "entity_types": [e["name"] for e in ontology.get("entity_types", [])],
        }, ensure_ascii=False))

    return 0


def cmd_ontology(args):
    """只生成本体定义"""
    if not args.file or not args.demand:
        print("❌ 需要 --file 和 --demand 参数")
        return 1

    print_header("生成本体定义")
    text = extract_text(args.file)
    print(f"  文件大小: {len(text):,} 字符")

    llm = LLMClient()
    ontology = generate_ontology(text, args.demand, llm)

    import json as _json
    print(f"\n{'='*60}")
    print(_json.dumps(ontology, ensure_ascii=False, indent=2))

    if args.output:
        Path(args.output).write_text(_json.dumps(ontology, ensure_ascii=False, indent=2))
        print(f"\n  已保存到: {args.output}")

    return 0


def cmd_query(args):
    """查询图谱"""
    store = get_kuzu_store()

    if args.search:
        print_header(f"搜索: {args.search}")
        results = store.search(args.graph_id, args.search, limit=args.limit)
        for r in results:
            print(f"  📌 {r['name']} ({r['entity_type']})")
            print(f"     {r['summary'][:100]}")
            print()
        print(f"  共 {len(results)} 条结果")

    elif args.list_nodes:
        print_header(f"节点列表: {args.graph_id}")
        nodes = store.fetch_all_nodes(args.graph_id, limit=args.limit)
        for n in nodes:
            print(f"  📌 {n['name']} [{n['entity_type']}]")

    elif args.list_edges:
        print_header(f"关系列表: {args.graph_id}")
        edges = store.fetch_all_edges(args.graph_id, limit=args.limit)
        for e in edges:
            print(f"  🔗 {e['source_label']} --[{e['type_']}]--> {e['target_label']}")
            if e.get('fact'):
                print(f"     {e['fact']}")

    return 0


def cmd_stats(args):
    """查看统计"""
    store = get_kuzu_store()
    stats = store.get_graph_stats()
    print_header("Kuzu 图谱统计")
    print_result("总节点数", stats["total_nodes"])
    print_result("总关系数", stats["total_edges"])
    print_result("数据路径", store.db_path)

    import os as _os
    if _os.path.exists(store.db_path):
        size = sum(
            _os.path.getsize(_os.path.join(dp, f))
            for dp, _, fs in _os.walk(store.db_path)
            for f in fs
        )
        print_result("数据文件大小", f"{size/1024:.1f} KB")

    return 0


def cmd_clean(args):
    """清理图谱"""
    store = get_kuzu_store()
    if args.graph_id:
        store.delete_graph(args.graph_id)
        print(f"✅ 已删除图谱: {args.graph_id}")
    elif args.all:
        import shutil
        shutil.rmtree(store.db_path, ignore_errors=True)
        print(f"✅ 已清空所有数据")
    return 0


# ============================================================
# 入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="MiroFish CLI — 群体智能图谱构建工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python mirofish.py build --file doc.pdf --name "测试" --demand "模拟群体决策"
  python mirofish.py build --project-id proj_aef6aac0a911
  python mirofish.py ontology --file doc.pdf --demand "..." -o ontology.json
  python mirofish.py query --graph-id mirofish_xxx --search "关键词"
  python mirofish.py stats
        """
    )
    sub = parser.add_subparsers(dest="command", help="子命令")

    # build
    p_build = sub.add_parser("build", help="完整构建：文本 → 本体 → 图谱")
    p_build.add_argument("--file", "-f", help="输入文件路径 (pdf/txt/md/json)")
    p_build.add_argument("--name", "-n", default="Unnamed Project", help="项目名称")
    p_build.add_argument("--demand", "-d", help="模拟需求描述")
    p_build.add_argument("--project-id", "-p", help="重跑已有项目ID")
    p_build.add_argument("--batch-size", "-b", type=int, default=10,
                         help="每批 LLM 调用的 chunk 数 (默认10)")
    p_build.add_argument("--json", "-j", action="store_true", help="输出 JSON 格式结果")

    # ontology
    p_onto = sub.add_parser("ontology", help="只生成本体定义")
    p_onto.add_argument("--file", "-f", required=True, help="输入文件路径")
    p_onto.add_argument("--demand", "-d", required=True, help="模拟需求描述")
    p_onto.add_argument("--output", "-o", help="输出 JSON 文件路径")

    # query
    p_query = sub.add_parser("query", help="查询图谱")
    p_query.add_argument("--graph-id", "-g", required=True, help="图谱 ID")
    p_query.add_argument("--search", "-s", help="搜索关键词")
    p_query.add_argument("--list-nodes", action="store_true", help="列出所有节点")
    p_query.add_argument("--list-edges", action="store_true", help="列出所有关系")
    p_query.add_argument("--limit", "-l", type=int, default=50, help="结果数量限制")

    # stats
    sub.add_parser("stats", help="查看统计")

    # clean
    p_clean = sub.add_parser("clean", help="清理数据")
    p_clean.add_argument("--graph-id", "-g", help="删除指定图谱")
    p_clean.add_argument("--all", "-a", action="store_true", help="清空所有数据")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return 1

    commands = {
        "build": cmd_build,
        "ontology": cmd_ontology,
        "query": cmd_query,
        "stats": cmd_stats,
        "clean": cmd_clean,
    }

    try:
        return commands[args.command](args)
    except Exception as e:
        print(f"\n❌ 错误: {e}")
        if os.environ.get("DEBUG"):
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
