"""Local text embeddings for semantic search.

Default: sentence-transformers all-MiniLM-L6-v2 (384-d, runs on CPU, no API key).
"hash" backend: deterministic feature-hashing embedder with the same
dimension, used in tests/CI so they don't need the model download.
"""
from __future__ import annotations

import hashlib
import math
import re
import threading

from .config import get_settings

_model = None
_lock = threading.Lock()


def _st_model():
    global _model
    with _lock:
        if _model is None:
            from sentence_transformers import SentenceTransformer

            _model = SentenceTransformer(get_settings().embedding_model, device="cpu")
    return _model


def _hash_embed(text: str, dim: int) -> list[float]:
    vec = [0.0] * dim
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    feats = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
    for t in feats:
        h = int.from_bytes(hashlib.blake2b(t.encode(), digest_size=8).digest(), "big")
        vec[h % dim] += 1.0 if (h >> 63) & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed_texts(texts: list[str]) -> list[list[float]]:
    s = get_settings()
    if s.embedding_backend == "hash":
        return [_hash_embed(t, s.embedding_dim) for t in texts]
    vecs = _st_model().encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vecs]


def embed_text(text: str) -> list[float]:
    return embed_texts([text])[0]
