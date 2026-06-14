-- ============================================================
-- SQLRAG Vector Module - SQLite Schema
-- 关系型元数据：知识库 / 文档 / 分块
-- 向量本体存放在 Chroma（chroma_data/），不再使用 VectorIndex 表
-- 删除策略：硬删除（无 IsDeleted 列），TextChunks 通过外键级联
-- ============================================================

PRAGMA foreign_keys = ON;

-- 知识库
CREATE TABLE IF NOT EXISTS KnowledgeBases (
    KnowledgeBaseId INTEGER PRIMARY KEY AUTOINCREMENT,
    Name            TEXT    NOT NULL,
    Description     TEXT,
    CreatedAt       TEXT    DEFAULT CURRENT_TIMESTAMP,
    UpdatedAt       TEXT    DEFAULT CURRENT_TIMESTAMP
);

-- 文档
CREATE TABLE IF NOT EXISTS Documents (
    DocumentId      INTEGER PRIMARY KEY AUTOINCREMENT,
    KnowledgeBaseId INTEGER,
    Title           TEXT    NOT NULL,
    Content         TEXT    NOT NULL,
    Source          TEXT,
    Metadata        TEXT    DEFAULT '{}',
    CreatedAt       TEXT    DEFAULT CURRENT_TIMESTAMP,
    UpdatedAt       TEXT    DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (KnowledgeBaseId)
        REFERENCES KnowledgeBases(KnowledgeBaseId)
        ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_kb ON Documents(KnowledgeBaseId);

-- 分块
CREATE TABLE IF NOT EXISTS TextChunks (
    ChunkId    INTEGER PRIMARY KEY AUTOINCREMENT,
    DocumentId INTEGER NOT NULL,
    ChunkIndex INTEGER NOT NULL,
    ChunkText  TEXT    NOT NULL,
    ChunkHash  TEXT,
    CreatedAt  TEXT    DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (DocumentId)
        REFERENCES Documents(DocumentId)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chunks_doc ON TextChunks(DocumentId);
