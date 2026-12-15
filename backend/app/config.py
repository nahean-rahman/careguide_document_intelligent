"""Runtime configuration, read from environment variables (see .env.example)."""
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://careguide:careguide@localhost:5432/careguide"
    redis_url: str = "redis://localhost:6379/0"
    storage_dir: Path = Path("./storage")
    # Also keep each upload in Postgres and restore it when the disk copy is gone (ephemeral disks).
    store_files_in_db: bool = False
    # "rq" = enqueue on Redis and let the worker process it; "sync" = run inline
    # (used by tests and for a no-Redis local run); "thread" = a background thread
    # inside the API process (single-instance hosting without Redis).
    job_mode: str = "rq"
    queue_name: str = "documents"

    # Embeddings: "sentence-transformers" (local all-MiniLM-L6-v2), "onnx" (same model via onnxruntime) or "hash"
    # (deterministic hashing trick, no model download; for tests/CI).
    embedding_backend: str = "sentence-transformers"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384
    onnx_model_dir: Path = Path("./models/all-MiniLM-L6-v2-onnx")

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
    # Per file. Large enough for ~1,000-page PDFs; uploads are streamed to disk, never held in memory.
    max_upload_mb: int = 300
    # pages OCR'd at once within one PDF (each runs poppler + Tesseract as separate processes);
    # 0 = one per CPU, up to 4. Set 1 on very small hosts.
    ocr_workers: int = 0
    # upload requests allowed per client per minute (0 = no limit); a batch of files is one request
    upload_rate_per_minute: int = 0

    # Duplicate detection threshold on the fuzzy score (0..1).
    duplicate_threshold: float = 0.85


    @field_validator("database_url")
    @classmethod
    def _psycopg_driver(cls, v: str) -> str:
        # Hosted Postgres providers hand out postgres:// or postgresql:// URLs; use the psycopg 3 driver.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
