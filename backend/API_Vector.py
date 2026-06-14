from fastapi import APIRouter, Depends, UploadFile, File
from fastapi.responses import JSONResponse
import json
import os
import logging
from datetime import datetime
from typing import List, Dict, Any
from langchain_text_splitters import RecursiveCharacterTextSplitter
from config import settings
from database import get_vector_db_connection
import vector_store

router = APIRouter(prefix="/vector", tags=["VectorDB"])


# ---------- 工具函数 ----------

def _rows_to_dicts(cursor) -> List[Dict[str, Any]]:
    """sqlite3 cursor → list of dicts，列名从 cursor.description 取。"""
    if cursor.description is None:
        return []
    columns = [col[0] for col in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


# ---------- 文档管理 ----------

@router.get("/documents")
async def get_documents(knowledge_base_id: int = None, conn=Depends(get_vector_db_connection)):
    cursor = conn.cursor()
    if knowledge_base_id:
        cursor.execute("""
            SELECT d.*, kb.Name AS KnowledgeBaseName
            FROM Documents d
            LEFT JOIN KnowledgeBases kb ON d.KnowledgeBaseId = kb.KnowledgeBaseId
            WHERE d.KnowledgeBaseId = ?
            ORDER BY d.CreatedAt DESC
        """, (knowledge_base_id,))
    else:
        cursor.execute("""
            SELECT d.*, kb.Name AS KnowledgeBaseName
            FROM Documents d
            LEFT JOIN KnowledgeBases kb ON d.KnowledgeBaseId = kb.KnowledgeBaseId
            ORDER BY d.CreatedAt DESC
        """)
    return {"documents": _rows_to_dicts(cursor)}


@router.post("/documents")
async def create_document(data: Dict[str, Any], conn=Depends(get_vector_db_connection)):
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO Documents (Title, Content, Source, Metadata, KnowledgeBaseId) VALUES (?, ?, ?, ?, ?)",
        (data.get("title"), data.get("content"), data.get("source"),
         data.get("metadata", "{}"), data.get("knowledge_base_id")),
    )
    conn.commit()
    return {"message": "Document created", "document_id": cursor.lastrowid}


@router.put("/documents/{document_id}")
async def update_document(document_id: int, data: Dict[str, Any], conn=Depends(get_vector_db_connection)):
    """更新文档信息（目前支持修改 knowledge_base_id）"""
    cursor = conn.cursor()
    cursor.execute("SELECT DocumentId FROM Documents WHERE DocumentId = ?", (document_id,))
    if not cursor.fetchone():
        return JSONResponse(status_code=404, content={"message": "文档不存在"})
    try:
        if "knowledge_base_id" in data:
            cursor.execute(
                "UPDATE Documents SET KnowledgeBaseId = ? WHERE DocumentId = ?",
                (data["knowledge_base_id"], document_id),
            )
        conn.commit()
        return {"message": "文档已更新"}
    except Exception as e:
        conn.rollback()
        return JSONResponse(status_code=500, content={"message": f"更新失败: {str(e)}"})


@router.get("/documents/{document_id}")
async def get_document(document_id: int, conn=Depends(get_vector_db_connection)):
    """获取单个文档的详细信息"""
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM Documents WHERE DocumentId = ?", (document_id,))
    row = cursor.fetchone()
    if not row:
        return JSONResponse(status_code=404, content={"message": "文档不存在"})
    columns = [col[0] for col in cursor.description]
    return dict(zip(columns, row))


@router.get("/documents/{document_id}/chunks")
async def get_document_chunks(document_id: int, conn=Depends(get_vector_db_connection)):
    """获取指定文档的所有分块"""
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM TextChunks WHERE DocumentId = ? ORDER BY ChunkIndex",
        (document_id,),
    )
    chunks = _rows_to_dicts(cursor)

    # 如果没有分块，尝试从文档内容创建分块
    if not chunks:
        cursor.execute("SELECT Content FROM Documents WHERE DocumentId = ?", (document_id,))
        doc = cursor.fetchone()
        if doc:
            chunks = create_chunks_from_content(document_id, doc[0], conn)

    return {"chunks": chunks}


# ---------- 分块 ----------

def create_chunks_from_content(document_id: int, content: str, conn,
                                chunk_size: int = None, chunk_overlap: int = None) -> List[Dict]:
    """使用 LangChain RecursiveCharacterTextSplitter 创建分块并入库"""
    if not content:
        return []

    cs = chunk_size or settings.chunk_size
    co = chunk_overlap or settings.chunk_overlap

    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=cs,
        chunk_overlap=co,
        add_start_index=True,
        separators=["\n\n", "\n", "。", "！", "？", " ", ""],
    )

    texts = text_splitter.split_text(content)
    chunks = []

    cursor = conn.cursor()
    for i, chunk_text in enumerate(texts):
        cursor.execute(
            "INSERT INTO TextChunks (DocumentId, ChunkIndex, ChunkText) VALUES (?, ?, ?)",
            (document_id, i, chunk_text),
        )
        chunks.append({
            "ChunkId": cursor.lastrowid,
            "DocumentId": document_id,
            "ChunkIndex": i,
            "ChunkText": chunk_text,
            "CreatedAt": None,
        })
    conn.commit()

    logging.info(f"Created {len(chunks)} chunks for document {document_id}")
    return chunks


# ---------- 嵌入 ----------

def get_embedding(text: str) -> List[float]:
    """使用 Ollama Python 客户端获取文本的嵌入向量"""
    if not text or not text.strip():
        raise Exception("不能为空文本生成嵌入向量")

    try:
        import math
        import ollama

        client = ollama.Client(host=settings.ollama_base_url.rstrip('/'))

        def request_embedding(input_text: str) -> List[float]:
            response = client.embeddings(
                model=settings.embedding_model,
                prompt=input_text,
            )
            vector = response.get("embedding", [])
            if not vector:
                raise Exception("Ollama 返回了空的嵌入向量")

            # 修复部分模型偶发的 NaN 值问题
            if any(isinstance(v, float) and math.isnan(v) for v in vector):
                nan_count = sum(1 for v in vector if isinstance(v, float) and math.isnan(v))
                logging.warning(f"Embedding 中包含 {nan_count} 个 NaN 值，已替换为 0.0")
                vector = [0.0 if (isinstance(v, float) and math.isnan(v)) else v for v in vector]

            return vector

        retry_lengths = [None, 1200, 800, 500, 300, 150]
        last_error = None
        tried_lengths = set()

        for max_chars in retry_lengths:
            input_text = text if max_chars is None else text[:max_chars]
            if len(input_text) in tried_lengths:
                continue
            tried_lengths.add(len(input_text))

            try:
                if max_chars is not None:
                    logging.warning(
                        f"Embedding input too long, retrying with first {len(input_text)} chars"
                    )
                return request_embedding(input_text)
            except Exception as e:
                error_message = str(e)
                last_error = e
                if "input length exceeds the context length" not in error_message and "NaN" not in error_message:
                    raise
                logging.warning(
                    f"Embedding failed ({len(input_text)} chars), retrying with shorter text. Error: {error_message}"
                )

        raise last_error

    except ImportError as e:
        raise Exception(
            f"ollama library not importable in this Python interpreter ({e}). "
            "Run `python -m pip install ollama` in the SAME interpreter that runs the backend."
        )
    except Exception as e:
        error_message = str(e)
        if "connection" in error_message.lower() or "connect" in error_message.lower():
            logging.error(f"Cannot connect to Ollama at {settings.ollama_base_url}: {e}")
            raise Exception(f"无法连接到 Ollama，请确保 Ollama 已启动（{settings.ollama_base_url}）")
        logging.error(f"Embedding error: {e}")
        raise


def embed_chunks_for_document(document_id: int, conn) -> Dict:
    """为指定文档的所有未嵌入分块生成向量并存入 Chroma"""
    cursor = conn.cursor()

    # 拿到该文档全部分块
    cursor.execute(
        "SELECT c.ChunkId, c.ChunkText, c.ChunkIndex, d.KnowledgeBaseId "
        "FROM TextChunks c JOIN Documents d ON c.DocumentId = d.DocumentId "
        "WHERE c.DocumentId = ? ORDER BY c.ChunkIndex",
        (document_id,),
    )
    all_rows = cursor.fetchall()
    total_chunks = len(all_rows)

    # 已经在 Chroma 里的 chunk_id
    existing_ids = vector_store.get_existing_chunk_ids_for_document(document_id)
    rows = [r for r in all_rows if r[0] not in existing_ids]

    logging.info(
        f"Embedding document {document_id}: TextChunks={total_chunks}, "
        f"已存在向量={len(existing_ids)}, 待嵌入={len(rows)}"
    )

    if not rows:
        return {"message": "所有分块已嵌入，无需重复处理", "embedded": 0}

    embedded_count = 0
    failed_errors = []
    for chunk_id, chunk_text, chunk_index, kb_id in rows:
        if not chunk_text or not chunk_text.strip():
            logging.warning(f"Skipping empty chunk {chunk_id}")
            continue
        try:
            vector = get_embedding(chunk_text)
            vector_store.upsert_chunk(
                chunk_id=chunk_id,
                embedding=vector,
                chunk_text=chunk_text,
                document_id=document_id,
                chunk_index=chunk_index,
                knowledge_base_id=kb_id,
            )
            embedded_count += 1
            logging.info(f"Embedded chunk {chunk_id} for document {document_id}")
        except Exception as e:
            error_msg = str(e)
            logging.error(f"Failed to embed chunk {chunk_id}: {error_msg}")
            failed_errors.append(f"Chunk {chunk_id}: {error_msg}")
            continue

    logging.info(f"Embedded {embedded_count} chunks for document {document_id}")
    if embedded_count == 0 and failed_errors:
        raise Exception(f"所有分块嵌入失败，首个错误: {failed_errors[0]}")
    return {"message": f"成功嵌入 {embedded_count} 个分块", "embedded": embedded_count, "failed": len(failed_errors)}


@router.post("/documents/{document_id}/embed")
async def embed_document(document_id: int, conn=Depends(get_vector_db_connection)):
    """为指定文档的分块生成嵌入向量"""
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM TextChunks WHERE DocumentId = ?", (document_id,))
        chunk_count = cursor.fetchone()[0]

        if chunk_count == 0:
            cursor.execute("SELECT Content FROM Documents WHERE DocumentId = ?", (document_id,))
            doc = cursor.fetchone()
            if not doc:
                return JSONResponse(status_code=404, content={"message": "文档不存在"})
            create_chunks_from_content(document_id, doc[0], conn)

        return embed_chunks_for_document(document_id, conn)

    except Exception as e:
        logging.error(f"Error embedding document {document_id}: {e}")
        return JSONResponse(status_code=500, content={"message": f"嵌入失败: {str(e)}"})


# ---------- 上传 ----------

@router.post("/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    knowledge_base_id: int = None,
    conn=Depends(get_vector_db_connection),
):
    """上传文档并自动提取内容"""
    try:
        file_content = await file.read()
        file_ext = os.path.splitext(file.filename)[1].lower()

        # 提取文件内容
        if file_ext in ['.txt', '.md']:
            text_content = file_content.decode('utf-8', errors='ignore')
        elif file_ext == '.docx':
            text_content = extract_docx_content(file_content)
        elif file_ext == '.pdf':
            text_content = extract_pdf_content(file_content)
        else:
            text_content = file_content.decode('utf-8', errors='ignore')

        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO Documents (Title, Content, Source, Metadata, KnowledgeBaseId) VALUES (?, ?, ?, ?, ?)",
            (
                file.filename,
                text_content,
                f"上传文件: {file.filename}",
                json.dumps({
                    "filename": file.filename,
                    "filesize": len(file_content),
                    "filetype": file_ext,
                    "upload_time": datetime.now().isoformat(),
                }),
                knowledge_base_id,
            ),
        )
        conn.commit()

        document_id = cursor.lastrowid
        if not document_id:
            raise Exception("Failed to get document ID after insert")

        logging.info(f"Document uploaded: {file.filename}, ID: {document_id}")

        return JSONResponse(
            status_code=200,
            content={"message": "Document uploaded successfully", "filename": file.filename, "documentId": document_id},
        )

    except Exception as e:
        logging.error(f"Error uploading document: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"message": f"Error uploading document: {str(e)}", "error": True},
        )


# ---------- 分块预览 / 语义分块 / 提交 ----------

@router.post("/documents/{document_id}/preview-chunks")
async def preview_document_chunks(document_id: int, data: Dict[str, Any], conn=Depends(get_vector_db_connection)):
    """预览文档的分块结果（不入库）"""
    cursor = conn.cursor()
    cursor.execute("SELECT Content FROM Documents WHERE DocumentId = ?", (document_id,))
    doc = cursor.fetchone()
    if not doc:
        return JSONResponse(status_code=404, content={"message": "文档不存在"})

    content = doc[0]
    if not content:
        return {"chunks": []}

    chunk_size = data.get("chunk_size") or settings.chunk_size
    chunk_overlap = data.get("chunk_overlap") or settings.chunk_overlap

    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        add_start_index=True,
        separators=["\n\n", "\n", "。", "！", "？", " ", ""],
    )

    texts = text_splitter.split_text(content)
    chunks = [
        {"ChunkIndex": i, "ChunkText": t, "Length": len(t)}
        for i, t in enumerate(texts)
    ]

    return {"chunks": chunks, "total_chunks": len(chunks)}


def get_semantic_chunk_prompt():
    """从prompts目录加载semantic chunk prompt模板，返回 (system_prompt, user_prompt)"""
    prompt_path = os.path.join(os.path.dirname(__file__), "prompts", "vector_semantic_chunk.md")
    try:
        with open(prompt_path, "r", encoding="utf-8") as f:
            raw = f.read()

        system_prompt = ""
        user_prompt = ""
        current_section = None
        for line in raw.split("\n"):
            if line.strip() == "## System Prompt":
                current_section = "system"
                continue
            elif line.strip() == "## User Prompt":
                current_section = "user"
                continue
            elif line.startswith("## "):
                current_section = None
                continue

            if current_section == "system":
                system_prompt += line + "\n"
            elif current_section == "user":
                user_prompt += line + "\n"

        return system_prompt.strip(), user_prompt.strip()
    except Exception as e:
        print(f"Error reading semantic chunk prompt template: {e}")
        return "", ""


@router.post("/documents/{document_id}/semantic-chunk")
async def semantic_chunk_document(document_id: int, conn=Depends(get_vector_db_connection)):
    """调用大模型对文档进行语义分块"""
    cursor = conn.cursor()
    cursor.execute("SELECT Content FROM Documents WHERE DocumentId = ?", (document_id,))
    doc = cursor.fetchone()
    if not doc:
        return JSONResponse(status_code=404, content={"message": "文档不存在"})

    content = doc[0]
    if not content:
        return JSONResponse(status_code=400, content={"message": "文档内容为空"})

    if not settings.llm_api_key:
        return JSONResponse(status_code=400, content={"message": "未配置 LLM API Key，请在 .env 中设置 LLM_API_KEY"})

    try:
        from openai import OpenAI

        client = OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url)

        system_prompt, user_template = get_semantic_chunk_prompt()
        if not system_prompt or not user_template:
            raise Exception("Failed to load prompt template from backend/prompts/vector_semantic_chunk.md")
        user_prompt = user_template.replace("{content}", content)

        response = client.chat.completions.create(
            model=settings.llm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=8192,
        )

        result_text = response.choices[0].message.content

        try:
            result = json.loads(result_text)
        except json.JSONDecodeError:
            import re
            json_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', result_text)
            if json_match:
                result = json.loads(json_match.group(1))
            else:
                raise

        chunks = result.get("chunks", [])
        chunked_result = [
            {"ChunkIndex": i, "ChunkText": t, "Length": len(t)}
            for i, t in enumerate(chunks)
        ]

        logging.info(f"Semantic chunked document {document_id}: {len(chunks)} chunks")

        return {
            "original_content": content,
            "chunks": chunked_result,
            "total_chunks": len(chunks),
        }

    except ImportError:
        return JSONResponse(status_code=500, content={"message": "openai library not installed, please install: pip install openai"})
    except Exception as e:
        logging.error(f"Error semantic chunking document {document_id}: {e}")
        return JSONResponse(status_code=500, content={"message": f"语义分块失败: {str(e)}"})


@router.post("/documents/{document_id}/commit-chunks")
async def commit_document_chunks(document_id: int, data: Dict[str, Any], conn=Depends(get_vector_db_connection)):
    """将文档按指定参数切块并入库，同时生成向量嵌入"""
    cursor = conn.cursor()
    cursor.execute("SELECT Content FROM Documents WHERE DocumentId = ?", (document_id,))
    doc = cursor.fetchone()
    if not doc:
        return JSONResponse(status_code=404, content={"message": "文档不存在"})

    content = doc[0]
    if not content:
        return JSONResponse(status_code=400, content={"message": "文档内容为空"})

    # 重提交：先删旧向量 + 旧分块
    vector_store.delete_by_document_id(document_id)
    cursor.execute("DELETE FROM TextChunks WHERE DocumentId = ?", (document_id,))
    conn.commit()

    chunk_size = data.get("chunk_size") or settings.chunk_size
    chunk_overlap = data.get("chunk_overlap") or settings.chunk_overlap

    chunks = create_chunks_from_content(document_id, content, conn,
                                         chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    try:
        embed_result = embed_chunks_for_document(document_id, conn)
        embedded = embed_result.get("embedded", 0)
    except Exception as e:
        logging.error(f"Embedding failed during commit: {e}")
        return JSONResponse(status_code=500, content={"message": f"分块已创建，但向量嵌入失败: {str(e)}"})

    return {
        "message": f"已创建 {len(chunks)} 个分块，已嵌入 {embedded} 个向量",
        "total_chunks": len(chunks),
        "embedded": embedded,
        "failed": embed_result.get("failed", 0),
    }


@router.post("/documents/{document_id}/commit-chunks-raw")
async def commit_document_chunks_raw(document_id: int, data: Dict[str, Any], conn=Depends(get_vector_db_connection)):
    """将指定的分块列表直接入库（用于语义分块结果），并生成向量嵌入"""
    cursor = conn.cursor()
    cursor.execute("SELECT DocumentId FROM Documents WHERE DocumentId = ?", (document_id,))
    if not cursor.fetchone():
        return JSONResponse(status_code=404, content={"message": "文档不存在"})

    chunks_text = data.get("chunks", [])
    if not chunks_text:
        return JSONResponse(status_code=400, content={"message": "分块列表为空"})

    # 重提交：先删旧向量 + 旧分块
    vector_store.delete_by_document_id(document_id)
    cursor.execute("DELETE FROM TextChunks WHERE DocumentId = ?", (document_id,))
    conn.commit()

    for i, chunk_text in enumerate(chunks_text):
        cursor.execute(
            "INSERT INTO TextChunks (DocumentId, ChunkIndex, ChunkText) VALUES (?, ?, ?)",
            (document_id, i, chunk_text),
        )
    conn.commit()

    try:
        embed_result = embed_chunks_for_document(document_id, conn)
        embedded = embed_result.get("embedded", 0)
    except Exception as e:
        logging.error(f"Embedding failed during raw commit: {e}")
        return JSONResponse(status_code=500, content={"message": f"分块已入库，但向量嵌入失败: {str(e)}"})

    return {
        "message": f"已入库 {len(chunks_text)} 个分块，已嵌入 {embedded} 个向量",
        "total_chunks": len(chunks_text),
        "embedded": embedded,
        "failed": embed_result.get("failed", 0),
    }


# ---------- 文件解析 ----------

def extract_docx_content(file_content: bytes) -> str:
    """提取Word文档内容"""
    try:
        from docx import Document
        import io

        doc = Document(io.BytesIO(file_content))
        return '\n'.join(p.text for p in doc.paragraphs)
    except Exception as e:
        logging.error(f"Error extracting docx: {e}")
        return ""


def extract_pdf_content(file_content: bytes) -> str:
    """提取PDF文档内容"""
    try:
        from PyPDF2 import PdfReader
        import io

        reader = PdfReader(io.BytesIO(file_content))
        return '\n'.join(page.extract_text() for page in reader.pages)
    except Exception as e:
        logging.error(f"Error extracting pdf: {e}")
        return ""


# ---------- 配置 ----------

@router.get("/config")
async def get_config():
    """获取当前配置"""
    return {
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
        "embedding_model": settings.embedding_model,
        "ollama_base_url": settings.ollama_base_url,
    }


@router.put("/config")
async def update_config(data: Dict[str, Any]):
    """更新 .env 文件中的配置（chunk_size, chunk_overlap, embedding_model）"""
    allowed_keys = {"chunk_size", "chunk_overlap", "embedding_model", "ollama_base_url"}
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

    try:
        with open(env_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        key_to_env = {
            "chunk_size": "CHUNK_SIZE",
            "chunk_overlap": "CHUNK_OVERLAP",
            "embedding_model": "EMBEDDING_MODEL",
            "ollama_base_url": "OLLAMA_BASE_URL",
        }

        updated = []
        changed = {}
        for line in lines:
            stripped = line.strip()
            for key in allowed_keys:
                env_key = key_to_env[key]
                if stripped.startswith(env_key + "="):
                    new_val = str(data.get(key))
                    if new_val and key in data:
                        old_val = stripped.split("=", 1)[1]
                        if old_val != new_val:
                            changed[key] = (old_val, new_val)
                            line = f"{env_key}={new_val}\n"
                    break
            updated.append(line)

        if changed:
            with open(env_path, "w", encoding="utf-8") as f:
                f.writelines(updated)
            for key, (_, new_val) in changed.items():
                setattr(settings, key, int(new_val) if key in ("chunk_size", "chunk_overlap") else new_val)
            logging.info(f"Config updated: {changed}")
            return {"message": "配置已更新", "changed": {k: {"old": v[0], "new": v[1]} for k, v in changed.items()}}
        else:
            return {"message": "配置无变化", "changed": {}}

    except Exception as e:
        logging.error(f"Error updating config: {e}")
        return JSONResponse(status_code=500, content={"message": f"更新配置失败: {str(e)}"})


# ---------- 知识库管理 ----------

@router.get("/knowledge-bases")
async def get_knowledge_bases(conn=Depends(get_vector_db_connection)):
    """获取所有知识库"""
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM KnowledgeBases ORDER BY CreatedAt DESC")
    return {"knowledge_bases": _rows_to_dicts(cursor)}


@router.post("/knowledge-bases")
async def create_knowledge_base(data: Dict[str, Any], conn=Depends(get_vector_db_connection)):
    """创建知识库"""
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO KnowledgeBases (Name, Description) VALUES (?, ?)",
        (data.get("name"), data.get("description", "")),
    )
    conn.commit()
    return {"message": "知识库已创建", "knowledge_base_id": cursor.lastrowid}


@router.put("/knowledge-bases/{kb_id}")
async def update_knowledge_base(kb_id: int, data: Dict[str, Any], conn=Depends(get_vector_db_connection)):
    """更新知识库名称/描述"""
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE KnowledgeBases SET Name = ?, Description = ?, UpdatedAt = CURRENT_TIMESTAMP WHERE KnowledgeBaseId = ?",
        (data.get("name"), data.get("description", ""), kb_id),
    )
    if cursor.rowcount == 0:
        return JSONResponse(status_code=404, content={"message": "知识库不存在"})
    conn.commit()
    return {"message": "知识库已更新"}


@router.delete("/knowledge-bases/{kb_id}")
async def delete_knowledge_base(kb_id: int, conn=Depends(get_vector_db_connection)):
    """删除知识库（硬删除），同时将下属文档的 KnowledgeBaseId 置 NULL"""
    cursor = conn.cursor()
    try:
        # 先解除文档关联（外键 ON DELETE SET NULL 也会自动做，但显式更清楚）
        cursor.execute("UPDATE Documents SET KnowledgeBaseId = NULL WHERE KnowledgeBaseId = ?", (kb_id,))
        cursor.execute("DELETE FROM KnowledgeBases WHERE KnowledgeBaseId = ?", (kb_id,))
        if cursor.rowcount == 0:
            conn.rollback()
            return JSONResponse(status_code=404, content={"message": "知识库不存在"})
        conn.commit()
        return {"message": "知识库已删除，下属文档已解除关联"}
    except Exception as e:
        conn.rollback()
        logging.error(f"Error deleting knowledge base {kb_id}: {e}")
        return JSONResponse(status_code=500, content={"message": f"删除失败: {str(e)}"})


@router.get("/chunks")
async def get_chunks(conn=Depends(get_vector_db_connection)):
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM TextChunks")
    return {"chunks": _rows_to_dicts(cursor)}


@router.delete("/documents/{document_id}")
async def delete_document(document_id: int, conn=Depends(get_vector_db_connection)):
    """删除文档及其关联的 TextChunks 和 Chroma 向量（硬删除）"""
    cursor = conn.cursor()

    cursor.execute("SELECT DocumentId FROM Documents WHERE DocumentId = ?", (document_id,))
    if not cursor.fetchone():
        return JSONResponse(status_code=404, content={"message": "文档不存在"})

    try:
        # 1. 删 Chroma 向量
        vector_store.delete_by_document_id(document_id)
        # 2. 删分块（若 PRAGMA foreign_keys=ON 也会级联，显式调用更清楚）
        cursor.execute("DELETE FROM TextChunks WHERE DocumentId = ?", (document_id,))
        # 3. 删文档
        cursor.execute("DELETE FROM Documents WHERE DocumentId = ?", (document_id,))
        conn.commit()
        logging.info(f"Document {document_id} 及其分块/向量已删除")
        return {"message": "文档及关联数据已删除"}

    except Exception as e:
        conn.rollback()
        logging.error(f"Error deleting document {document_id}: {e}")
        return JSONResponse(status_code=500, content={"message": f"删除失败: {str(e)}"})


# ---------- 索引管理（Chroma collection） ----------

@router.post("/index/create")
async def create_vector_index():
    """确保 Chroma collection 存在（幂等）。"""
    try:
        vector_store.get_collection()
        logging.info("Vector collection ready")
        return {"message": "向量索引已就绪"}
    except Exception as e:
        logging.error(f"Error creating vector collection: {e}")
        return JSONResponse(status_code=500, content={"message": f"向量索引创建失败: {str(e)}"})


@router.post("/index/drop")
async def drop_vector_index():
    """清空整个 Chroma collection（删除所有向量）。"""
    try:
        vector_store.reset_collection()
        logging.info("Vector collection cleared")
        return {"message": "向量索引已清空"}
    except Exception as e:
        logging.error(f"Error dropping vector collection: {e}")
        return JSONResponse(status_code=500, content={"message": f"删除向量索引失败: {str(e)}"})


# ---------- QA ----------

@router.post("/qa")
async def vector_qa(data: Dict[str, Any], conn=Depends(get_vector_db_connection)):
    question = data.get("question", "")

    if not question:
        return {"answer": "请输入问题", "sources": []}

    try:
        # 1. 问题嵌入
        query_vector = get_embedding(question)

        # 2. Chroma 相似度检索
        hits = vector_store.query_similar(query_vector, top_k=5)
        if not hits:
            return {"answer": "没有找到相关文档来回答您的问题。", "sources": []}

        # 3. 回 SQLite 取详情，保持返回 schema 一致
        chunk_ids = [h["chunk_id"] for h in hits]
        placeholders = ",".join("?" * len(chunk_ids))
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

        # 按检索顺序回填
        sources = []
        for h in hits:
            row = details.get(h["chunk_id"])
            if not row:
                continue
            sources.append({
                "ChunkId": row[0],
                "DocumentId": row[1],
                "ChunkIndex": row[2],
                "ChunkText": row[3],
                "Title": row[4],
            })

        # 4. LLM 生成回答
        answer = generate_answer_with_sources(question, sources)

        return {"answer": answer, "sources": sources}

    except Exception as e:
        print(f"Error in vector_qa: {e}")
        import traceback
        traceback.print_exc()
        return {"answer": f"抱歉，处理问题时发生错误: {str(e)}", "sources": []}


def get_vector_qa_prompt():
    """从prompts目录加载Vector QA answer prompt模板"""
    prompt_path = os.path.join(os.path.dirname(__file__), "prompts", "vector_qa_answer.md")
    try:
        with open(prompt_path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        print(f"Error reading vector QA prompt template: {e}")
        return ""


def generate_answer_with_sources(question: str, sources: list) -> str:
    """基于检索到的内容使用LLM生成回答"""
    try:
        from openai import OpenAI

        api_key = settings.llm_api_key
        if not api_key:
            raise Exception("LLM_API_KEY not set in .env file")

        masked_key = api_key[:-10] + "**********" if len(api_key) > 10 else "**********"
        logging.info(f"Vector QA - LLM API Key loaded: {masked_key}")
        logging.info(f"Vector QA - LLM Base URL: {settings.llm_base_url}")
        logging.info(f"Vector QA - LLM Model: {settings.llm_model}")

        client = OpenAI(api_key=api_key, base_url=settings.llm_base_url)

        template = get_vector_qa_prompt()
        if not template:
            raise Exception("Failed to load prompt template from backend/prompts/vector_qa_answer.md")

        context_text = ""
        for idx, source in enumerate(sources):
            context_text += f"\n【文档 {idx + 1}】\n"
            context_text += f"标题: {source.get('Title', '无标题')}\n"
            context_text += f"内容: {source.get('ChunkText', '')[:1000]}...\n"

        prompt = template.replace("{context_text}", context_text).replace("{question}", question)

        response = client.chat.completions.create(
            model=settings.llm_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
            max_tokens=1000,
        )

        answer = response.choices[0].message.content

        logging.info(f"Vector QA - Question: {question}")
        logging.info(f"Vector QA - Answer: {answer}")

        return answer

    except Exception as e:
        logging.error(f"Error in generate_answer_with_sources: {e}")

        # 降级方案
        if sources:
            return f"根据检索到的 {len(sources)} 个文档，我为您整理了相关信息。\n\n" + \
                   "\n".join([f"• {s.get('Title', '文档')}: {s.get('ChunkText', '')[:200]}..."
                             for s in sources])
        else:
            return "抱歉，没有找到相关文档来回答您的问题。"
