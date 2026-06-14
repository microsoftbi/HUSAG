from fastapi import APIRouter
from fastapi.responses import JSONResponse
from typing import Dict, Any
import json
import os
import re
import logging

from config import settings
import graph_store

router = APIRouter(prefix="/graph", tags=["GraphDB"])


# ---------- 工具：日志 / Schema / Prompt ----------

def log_llm_interaction(question: str, cypher: str) -> None:
    logging.info(f"User Question: {question}")
    logging.info(f"Generated Cypher: {cypher}")
    logging.info("-" * 80)


def get_schema_content() -> str:
    """读取 GraphDB Schema 描述文件（喂给 LLM）。"""
    schema_path = os.path.join(os.path.dirname(__file__), "00_GraphDB_SchemaOnly.cypher")
    try:
        with open(schema_path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        logging.error(f"Error reading schema file: {e}")
        return ""


def extract_cypher_from_response(response: str) -> str:
    """从 LLM 响应中提取 Cypher 语句。"""
    m = re.search(r"```(?:cypher|sql)?\s*([\s\S]*?)\s*```", response)
    if m:
        return m.group(1).strip()
    return response.strip()


def _load_prompt(filename: str) -> str:
    path = os.path.join(os.path.dirname(__file__), "prompts", filename)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        logging.error(f"Error reading prompt template {filename}: {e}")
        return ""


# ---------- LLM 生成 / 修复 Cypher ----------

def call_llm_generate_cypher(question: str, schema: str) -> str:
    """调用大模型生成 Cypher 查询。"""
    try:
        from langchain_deepseek import ChatDeepSeek
        from langchain_core.messages import HumanMessage

        api_key = settings.llm_api_key
        if not api_key:
            raise Exception("LLM_API_KEY not set in .env file")

        llm = ChatDeepSeek(
            model=settings.llm_model,
            api_key=api_key,
            base_url=settings.llm_base_url,
            temperature=0,
            max_tokens=5000,
            extra_body={"thinking": {"type": "disabled"}},
        )

        template = _load_prompt("graph_sql_generation.md")
        if not template:
            raise Exception("Failed to load prompt template from backend/prompts/graph_sql_generation.md")
        prompt = template.replace("{schema}", schema).replace("{question}", question)

        response = llm.invoke([HumanMessage(content=prompt)])
        return extract_cypher_from_response(response.content)
    except ImportError:
        raise Exception("langchain_deepseek library not installed, please install: pip install langchain-deepseek langchain-core")


def call_llm_fix_cypher(question: str, failed_cypher: str, error: str, schema: str) -> str:
    """调用大模型修正 Cypher 查询。"""
    try:
        from langchain_deepseek import ChatDeepSeek
        from langchain_core.messages import HumanMessage

        api_key = settings.llm_api_key
        if not api_key:
            raise Exception("LLM_API_KEY not set in .env file")

        llm = ChatDeepSeek(
            model=settings.llm_model,
            api_key=api_key,
            base_url=settings.llm_base_url,
            temperature=0,
            max_tokens=5000,
        )

        template = _load_prompt("graph_sql_fix.md")
        if not template:
            raise Exception("Failed to load prompt template from backend/prompts/graph_sql_fix.md")
        prompt = (template.replace("{schema}", schema)
                          .replace("{question}", question)
                          .replace("{failed_sql}", failed_cypher)
                          .replace("{error}", error))

        response = llm.invoke([HumanMessage(content=prompt)])
        return extract_cypher_from_response(response.content)
    except ImportError:
        raise Exception("langchain_deepseek library not installed, please install: pip install langchain-deepseek langchain-core")


# ---------- 执行 Cypher 并格式化 ----------

def _format_cell(v: Any) -> str:
    """把 Cypher 返回值（含 dict/list）渲染为人类可读字符串。"""
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        try:
            return json.dumps(v, ensure_ascii=False)
        except Exception:
            return str(v)
    return str(v)


def execute_cypher_and_format_result(cypher: str) -> str:
    """执行 Cypher 并把结果格式化为可读文本。"""
    try:
        columns, rows = graph_store.run_cypher(cypher)

        if not rows:
            return "查询结果为空"

        out = ["查询结果：", "-" * 80]
        if columns:
            out.append(" | ".join(str(c) for c in columns))
            out.append("-" * 80)
        for row in rows:
            out.append(" | ".join(_format_cell(c) for c in row))
        out.append("-" * 80)
        out.append(f"共 {len(rows)} 条记录")
        return "\n".join(out)
    except Exception as e:
        return f"执行Cypher时出错: {str(e)}"


# ---------- 路由 ----------

@router.get("/data")
async def get_graph_data():
    """返回完整的图数据，前端 vis-network 渲染用。"""
    try:
        return graph_store.fetch_full_graph()
    except Exception as e:
        logging.error(f"Error in get_graph_data: {e}")
        import traceback
        traceback.print_exc()
        return {"nodes": [], "edges": [], "error": str(e)}


@router.post("/qa")
async def graph_qa(data: Dict[str, Any]):
    """自然语言问图：LLM → Cypher → 执行 → 返回。"""
    question = data.get("question", "")
    # 兼容前端可能传的 use_llm 字段；现在只剩 LLM 这一条路径，忽略该字段
    _ = data.get("use_llm", True)

    if not question:
        return {"answer": "请输入问题"}

    try:
        schema = get_schema_content()

        MAX_RETRIES = 2
        cypher = call_llm_generate_cypher(question, schema)
        log_llm_interaction(question, cypher)

        old_cypher = cypher
        error_msg = ""
        for attempt in range(MAX_RETRIES + 1):
            if attempt > 0:
                cypher = call_llm_fix_cypher(question, old_cypher, error_msg, schema)
                log_llm_interaction(question, cypher)

            result = execute_cypher_and_format_result(cypher)

            if not result.startswith("执行Cypher时出错"):
                break

            error_msg = result
            old_cypher = cypher
            logging.warning(
                f"Cypher 执行失败，第{attempt+1}次修正尝试 (question={question[:50]})"
            )

        return {
            "answer": result,
            # 前端字段名保留 generated_sql（虽然内容是 Cypher）
            "generated_sql": cypher,
        }

    except Exception as e:
        logging.error(f"Error in graph_qa: {e}")
        import traceback
        traceback.print_exc()
        return {"answer": f"抱歉，处理问题时发生错误: {str(e)}"}
