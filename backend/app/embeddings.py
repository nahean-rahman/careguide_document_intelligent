"""Local text embeddings for semantic search.

Default: sentence-transformers all-MiniLM-L6-v2 (384-d, runs on CPU, no API key).
"onnx" backend: the same model exported to ONNX and run with onnxruntime
(mean pooling + L2 norm, as sentence-transformers does). About a fifth of the
memory, without torch; used for the small hosted demo.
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


_onnx = None


def _onnx_model():
    global _onnx
    with _lock:
        if _onnx is None:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            d = get_settings().onnx_model_dir
            tok = Tokenizer.from_file(str(d / "tokenizer.json"))
            tok.enable_truncation(max_length=256)  # same limit as the sentence-transformers model
            tok.enable_padding(pad_id=0, pad_token="[PAD]")
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            sess = ort.InferenceSession(str(d / "model.onnx"), opts, providers=["CPUExecutionProvider"])
            _onnx = (tok, sess)
    return _onnx


def _onnx_embed(texts: list[str]) -> list[list[float]]:
    import numpy as np

    tok, sess = _onnx_model()
    enc = tok.encode_batch(texts)
    ids = np.array([e.ids for e in enc], dtype=np.int64)
    mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
    feeds = {"input_ids": ids, "attention_mask": mask}
    if any(i.name == "token_type_ids" for i in sess.get_inputs()):
        feeds["token_type_ids"] = np.zeros_like(ids)
    hidden = sess.run(None, feeds)[0]  # (batch, tokens, 384)
    m = mask[..., None].astype(np.float32)
    pooled = (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
    pooled /= np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12, None)
    return pooled.tolist()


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
    if s.embedding_backend == "onnx":
        return _onnx_embed(texts)
    vecs = _st_model().encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vecs]


def embed_text(text: str) -> list[float]:
    return embed_texts([text])[0]
