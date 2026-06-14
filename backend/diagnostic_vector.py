"""向量检索诊断脚本（基于 SQLite + Chroma）。

在 backend 目录下运行：
    python diagnostic_vector.py
"""

import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from API_Vector import get_embedding
from config import settings, get_sqlite_vector_path
import vector_store


def main():
    # 1. 检查 Ollama 嵌入
    print("=== 1. 检查嵌入模型 ===")
    print(f"模型: {settings.embedding_model}")
    qv = get_embedding("母猪")
    print(f"查询向量维度: {len(qv)}")

    # 2. 检查 SQLite 数据库
    print("\n=== 2. SQLite 概览 ===")
    print(f"路径: {get_sqlite_vector_path()}")
    conn = sqlite3.connect(get_sqlite_vector_path())
    try:
        cursor = conn.cursor()
        for table in ("KnowledgeBases", "Documents", "TextChunks"):
            cursor.execute(f"SELECT COUNT(*) FROM {table}")
            print(f"  {table}: {cursor.fetchone()[0]} 行")

        cursor.execute("SELECT ChunkId, DocumentId, ChunkIndex FROM TextChunks ORDER BY ChunkId LIMIT 10")
        print("  TextChunks 前 10 条:")
        for row in cursor.fetchall():
            print(f"    ChunkId={row[0]}, DocumentId={row[1]}, ChunkIndex={row[2]}")

        # 3. Chroma 概览
        print("\n=== 3. Chroma 概览 ===")
        print(f"路径: {settings.chroma_db_path}")
        total = vector_store.count_total()
        print(f"  collection 中向量总数: {total}")

        # 4. Chroma 检索
        print("\n=== 4. 测试相似度检索 ===")
        if total == 0:
            print("  collection 为空，跳过检索")
        else:
            hits = vector_store.query_similar(qv, top_k=5)
            print(f"  返回: {len(hits)} 条")
            for h in hits:
                print(f"    chunk_id={h['chunk_id']}, doc={h['document_id']}, distance={h['distance']:.4f}")

            # 5. JOIN 检查
            print("\n=== 5. SQLite JOIN 检查 ===")
            chunk_ids = [h["chunk_id"] for h in hits]
            placeholders = ",".join("?" * len(chunk_ids))
            cursor.execute(
                f"""
                SELECT c.ChunkId, c.DocumentId, d.Title
                FROM TextChunks c JOIN Documents d ON c.DocumentId = d.DocumentId
                WHERE c.ChunkId IN ({placeholders})
                """,
                chunk_ids,
            )
            for row in cursor.fetchall():
                print(f"    ChunkId={row[0]}, DocumentId={row[1]}, Title={row[2]}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
