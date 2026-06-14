"""Neo4j 图存储封装。

- GraphDatabase 单例 driver
- fetch_full_graph()：拉所有节点和关系，返回与原 SQL Server 版 /graph/data 相同 schema
- run_cypher()：执行 LLM 生成的 Cypher，返回 (columns, rows) 用于 QA 端点
- verify_connectivity() / close_driver()
"""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from neo4j import GraphDatabase
from neo4j.graph import Node, Relationship, Path

from config import settings


_driver = None

# SCREAMING_SNAKE_CASE → PascalCase（前端按 PascalCase 区分关系类型/颜色）
_REL_NAME_MAP = {
    "WORKS_AT": "WorksAt",
    "SUBORDINATE_OF": "SubordinateOf",
    "INVESTIGATES": "Investigates",
    "SUSPECT_OF": "SuspectOf",
    "PERPETRATOR_OF": "PerpetratorOf",
    "VICTIM_OF": "VictimOf",
    "LOCATED_IN": "LocatedIn",
    "OWNS": "Owns",
    "FOUND": "Found",
    "TRANSFERRED_TO": "TransferredTo",
    "WITNESS": "Witness",
    "RELATED_TO": "RelatedTo",
    "CONFLICT_WITH": "ConflictWith",
    "COOPERATES_WITH": "CooperatesWith",
    "REPORTED_BY": "ReportedBy",
    "CONNECTED_TO": "ConnectedTo",
    "OCCURS_AT": "OccursAt",
    "EVIDENCE_OF": "EvidenceOf",
    "COVERS_UP": "CoversUp",
    "COMMUNICATES_WITH": "CommunicatesWith",
}


def get_driver():
    """单例 Neo4j driver。"""
    global _driver
    if _driver is None:
        _driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password),
        )
        logging.info(f"Neo4j driver 就绪: {settings.neo4j_uri} (db={settings.neo4j_database})")
    return _driver


def close_driver() -> None:
    global _driver
    if _driver is not None:
        _driver.close()
        _driver = None
        logging.info("Neo4j driver 已关闭")


def verify_connectivity() -> None:
    """启动时连通性检查。"""
    driver = get_driver()
    driver.verify_connectivity()


def _to_pascal_rel(rel_type: str) -> str:
    """大写下划线 → PascalCase；映射不上则原样返回。"""
    return _REL_NAME_MAP.get(rel_type, rel_type)


def _value_to_jsonable(v: Any) -> Any:
    """把 neo4j Node/Relationship 等转为 dict；其它原样返回。"""
    if isinstance(v, Node):
        return {
            "_kind": "node",
            "_labels": list(v.labels),
            "_id": v.element_id,
            **dict(v),
        }
    if isinstance(v, Relationship):
        return {
            "_kind": "relationship",
            "_type": v.type,
            "_id": v.element_id,
            "_start": v.start_node.element_id if v.start_node else None,
            "_end": v.end_node.element_id if v.end_node else None,
            **dict(v),
        }
    if isinstance(v, Path):
        return {
            "_kind": "path",
            "nodes": [_value_to_jsonable(n) for n in v.nodes],
            "relationships": [_value_to_jsonable(r) for r in v.relationships],
        }
    if isinstance(v, list):
        return [_value_to_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _value_to_jsonable(x) for k, x in v.items()}
    return v


def run_cypher(cypher: str, params: Optional[Dict[str, Any]] = None) -> Tuple[List[str], List[List[Any]]]:
    """执行一段 Cypher，返回 (columns, rows)。Node/Relationship 自动转 dict。"""
    driver = get_driver()
    with driver.session(database=settings.neo4j_database) as session:
        result = session.run(cypher, params or {})
        columns = list(result.keys())
        rows = []
        for record in result:
            rows.append([_value_to_jsonable(record[c]) for c in columns])
    return columns, rows


def fetch_full_graph() -> Dict[str, Any]:
    """一次性拉所有节点和关系，构造 {nodes, edges}（与原 SQL Server 版 /graph/data 兼容）。"""
    driver = get_driver()
    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []

    # element_id (string) -> 我们的 "Person_1" 形式 id
    id_map: Dict[str, str] = {}
    counters: Dict[str, int] = {}

    with driver.session(database=settings.neo4j_database) as session:
        # 节点
        for record in session.run("MATCH (n) RETURN n"):
            node: Node = record["n"]
            labels = list(node.labels)
            if not labels:
                continue
            label = labels[0]  # 主标签
            counters[label] = counters.get(label, 0) + 1
            our_id = f"{label}_{counters[label]}"
            id_map[node.element_id] = our_id
            nodes.append({
                "id": our_id,
                "type": label,
                "data": dict(node),
            })

        # 边
        edge_counter = 0
        for record in session.run("MATCH (a)-[r]->(b) RETURN r, a, b"):
            rel: Relationship = record["r"]
            a_eid = record["a"].element_id
            b_eid = record["b"].element_id
            if a_eid not in id_map or b_eid not in id_map:
                continue
            edge_counter += 1
            edges.append({
                "id": f"edge_{edge_counter}",
                "type": _to_pascal_rel(rel.type),
                "from": id_map[a_eid],
                "to": id_map[b_eid],
                "data": dict(rel),
            })

    return {"nodes": nodes, "edges": edges}
