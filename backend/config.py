from pydantic_settings import BaseSettings, SettingsConfigDict
from dotenv import load_dotenv
import os

# 手动加载.env文件
env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(env_path)


class Settings(BaseSettings):
    backend_port: int = int(os.getenv("BACKEND_PORT", "8798"))

    # 向量库（SQLite + Chroma），相对 backend/
    sqlite_vector_db: str = os.getenv("SQLITE_VECTOR_DB", "vector.db")
    chroma_db_path: str = os.getenv("CHROMA_DB_PATH", "chroma_data")
    embedding_dimension: int = int(os.getenv("EMBEDDING_DIMENSION", "1024"))

    # 图数据库（Neo4j）
    neo4j_uri: str = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    neo4j_user: str = os.getenv("NEO4J_USER", "neo4j")
    neo4j_password: str = os.getenv("NEO4J_PASSWORD", "")
    neo4j_database: str = os.getenv("NEO4J_DATABASE", "neo4j")

    # 分块配置
    chunk_size: int = int(os.getenv("CHUNK_SIZE", "500"))
    chunk_overlap: int = int(os.getenv("CHUNK_OVERLAP", "100"))

    # Embedding 配置
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

    # LLM配置
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    llm_model: str = os.getenv("LLM_MODEL", "deepseek-chat")


settings = Settings()


def get_sqlite_vector_path() -> str:
    """SQLite 向量元数据库的绝对路径。"""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), settings.sqlite_vector_db)
