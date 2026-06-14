"""数据库初始化与连接依赖。

- Vector 模块：SQLite（关系元数据） + Chroma（向量本体，详见 vector_store.py）
- Graph 模块：Neo4j（详见 graph_store.py）
"""

import os
import sqlite3
import logging

from config import settings, get_sqlite_vector_path
import graph_store


def get_vector_db_connection():
    """SQLite 连接（Vector 模块的关系元数据）。

    check_same_thread=False：FastAPI 把 sync 依赖跑在线程池，
    再把连接交给事件循环线程上的 async endpoint 使用，会跨线程；
    每次请求都是独立连接，关闭线程检查是安全的。
    """
    conn = sqlite3.connect(get_sqlite_vector_path(), check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


def init_vector_db() -> None:
    """启动时初始化 SQLite vector 库：若文件不存在则按 DDL 建表。"""
    db_path = get_sqlite_vector_path()
    schema_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "00_VectorDB_SQLite.sql")

    is_new = not os.path.exists(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.commit()
        if is_new:
            logging.info(f"SQLite vector 库已创建: {db_path}")
        else:
            logging.info(f"SQLite vector 库已就绪: {db_path}")
    finally:
        conn.close()


def init_graph_db() -> None:
    """启动时验证 Neo4j 可连。种子数据由用户用 cypher-shell 单独导入。"""
    try:
        graph_store.verify_connectivity()
        logging.info(f"Neo4j 连通: {settings.neo4j_uri} (db={settings.neo4j_database})")
    except Exception as e:
        logging.error(f"Neo4j 连接失败 ({settings.neo4j_uri}): {e}")
        # 不抛异常 —— 让后端继续启动；调用 /graph/* 时会再次报错
