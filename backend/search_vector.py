"""命令行：对单个查询做向量检索（基于 Chroma + SQLite）。

用法：
    python search_vector.py "你的问题" [top_n]
"""

import os
import sys
import sqlite3

# 让脚本可以独立 cd 进 backend/ 后运行
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from API_Vector import get_embedding
from config import get_sqlite_vector_path
import vector_store


def search_similar_text(query_text: str, top_n: int = 5):
    """将 query_text 向量化，然后在 Chroma 中检索相似内容，回 SQLite 取详情。"""
    # 1. 嵌入
    vec = get_embedding(query_text)
    print(f"嵌入维度: {len(vec)}")

    # 2. Chroma 检索
    hits = vector_store.query_similar(vec, top_k=top_n)
    if not hits:
        return []

    # 3. 回 SQLite 拉详情
    chunk_ids = [h["chunk_id"] for h in hits]
    placeholders = ",".join("?" * len(chunk_ids))
    conn = sqlite3.connect(get_sqlite_vector_path())
    try:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT c.ChunkId, c.DocumentId, c.ChunkIndex, c.ChunkText, d.Title
            FROM TextChunks c JOIN Documents d ON c.DocumentId = d.DocumentId
            WHERE c.ChunkId IN ({placeholders})
            """,
            chunk_ids,
        )
        details = {row[0]: row for row in cursor.fetchall()}
    finally:
        conn.close()

    results = []
    for h in hits:
        row = details.get(h["chunk_id"])
        if not row:
            continue
        results.append({
            "ChunkId": row[0],
            "DocumentId": row[1],
            "ChunkIndex": row[2],
            "ChunkText": row[3],
            "Title": row[4],
            "Distance": h["distance"],
        })
    return results


if __name__ == "__main__":
    query = sys.argv[1] if len(sys.argv) > 1 else "母猪"
    top_n = int(sys.argv[2]) if len(sys.argv) > 2 else 5

    print(f"搜索: \"{query}\"  top_n={top_n}")
    print("=" * 60)

    results = search_similar_text(query, top_n)

    if not results:
        print("未找到结果")
    else:
        for i, r in enumerate(results, 1):
            print(f"\n--- 结果 {i} (distance={r['Distance']:.4f}) ---")
            print(f"  ChunkId:    {r['ChunkId']}")
            print(f"  DocumentId: {r['DocumentId']}")
            print(f"  Title:      {r['Title']}")
            print(f"  ChunkText:  {(r['ChunkText'] or '')[:200]}...")
