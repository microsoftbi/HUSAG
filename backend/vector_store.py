"""Chroma 向量存储封装。

集中所有 Chroma 调用，使 API 文件保持简洁。
- PersistentClient：本地文件存储
- collection 名为 text_chunks，cosine 距离
- metadata 存：chunk_id / document_id / knowledge_base_id / chunk_index
"""

import os
import logging
from typing import List, Dict, Any, Optional

import chromadb

from config import settings


_COLLECTION_NAME = "text_chunks"
_client = None


def get_chroma_client():
    """单例 PersistentClient。"""
    global _client
    if _client is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), settings.chroma_db_path)
        os.makedirs(path, exist_ok=True)
        _client = chromadb.PersistentClient(path=path)
        logging.info(f"Chroma PersistentClient 就绪: {path}")
    return _client


def get_collection():
    """拿到（或创建）text_chunks collection。"""
    client = get_chroma_client()
    return client.get_or_create_collection(
        name=_COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def reset_collection():
    """删除整个 collection 并重建（清空所有向量）。"""
    client = get_chroma_client()
    try:
        client.delete_collection(name=_COLLECTION_NAME)
    except Exception:
        pass  # 不存在则忽略
    return get_collection()


def upsert_chunk(chunk_id: int, embedding: List[float], chunk_text: str,
                 document_id: int, chunk_index: int,
                 knowledge_base_id: Optional[int] = None) -> None:
    """写入或更新一条向量。chunk_id 用 str 作为 Chroma id。"""
    collection = get_collection()
    metadata = {
        "chunk_id": int(chunk_id),
        "document_id": int(document_id),
        "chunk_index": int(chunk_index),
    }
    # Chroma metadata 不允许 None，需要时再加
    if knowledge_base_id is not None:
        metadata["knowledge_base_id"] = int(knowledge_base_id)

    collection.upsert(
        ids=[str(chunk_id)],
        embeddings=[embedding],
        metadatas=[metadata],
        documents=[chunk_text],
    )


def delete_by_chunk_ids(chunk_ids: List[int]) -> None:
    """按 chunk_id 批量删除。"""
    if not chunk_ids:
        return
    collection = get_collection()
    collection.delete(ids=[str(cid) for cid in chunk_ids])


def delete_by_document_id(document_id: int) -> None:
    """按文档 id 删除其下所有向量。"""
    collection = get_collection()
    collection.delete(where={"document_id": int(document_id)})


def get_existing_chunk_ids_for_document(document_id: int) -> set:
    """返回 Chroma 中已存在的、属于该文档的 chunk_id 集合。"""
    collection = get_collection()
    result = collection.get(where={"document_id": int(document_id)})
    ids = result.get("ids") or []
    return {int(i) for i in ids}


def query_similar(query_embedding: List[float], top_k: int = 5,
                  where: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """语义检索。返回 [{chunk_id, document_id, chunk_index, distance}, ...]，按距离升序。"""
    collection = get_collection()
    if collection.count() == 0:
        return []

    kwargs = {
        "query_embeddings": [query_embedding],
        "n_results": top_k,
    }
    if where:
        kwargs["where"] = where

    result = collection.query(**kwargs)
    ids = (result.get("ids") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]

    items = []
    for i, _id in enumerate(ids):
        meta = metadatas[i] or {}
        items.append({
            "chunk_id": int(meta.get("chunk_id", _id)),
            "document_id": int(meta.get("document_id", 0)),
            "chunk_index": int(meta.get("chunk_index", 0)),
            "distance": float(distances[i]) if i < len(distances) else None,
        })
    return items


def count_total() -> int:
    """collection 中向量总数。"""
    return get_collection().count()
