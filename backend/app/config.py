"""Runtime configuration, read from environment variables (see .env.example)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://careguide:careguide@localhost:5432/careguide"
    redis_url: str = "redis://localhost:6379/0"
    storage_dir: Path = Path("./storage")
    # "rq" = enqueue on Redis and let the worker process it; "sync" = run inline
    # (used by tests and for a no-Redis local run).
    job_mode: str = "rq"
    queue_name: str = "documents"

    # Embeddings: "sentence-transformers" (local all-MiniLM-L6-v2) or "hash"
    # (deterministic hashing trick, no model download; for tests/CI).
    embedding_backend: str = "sentence-transformers"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384

    # Optional LLM refinement. "none" (default) uses heuristics only.
    # "ollama" calls a local Ollama server; "anthropic" calls the Claude API.
    llm_provider: str = "none"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    llm_timeout_seconds: float = 60.0

    tesseract_lang: str = "eng"
    ocr_dpi: int = 300
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    max_upload_mb: int = 25

    # Duplicate detection threshold on the fuzzy score (0..1).
    duplicate_threshold: float = 0.85


@lru_cache
def get_settings() -> Settings:
    return Settings()
