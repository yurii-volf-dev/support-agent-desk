"""RAG clients: embedded BM25+vector RRF and remote hybrid-rag-ingestion-kit adapter."""

from __future__ import annotations

import hashlib
import math
import re
from abc import ABC, abstractmethod
from collections import Counter
from typing import Literal

import httpx

from support_desk.kb.loader import ChunkStrategy, KbChunk, KbDocument, chunk_documents
from support_desk.models import RetrievedChunk

SearchMode = Literal["hybrid", "bm25", "vector"]

STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "should",
        "that",
        "the",
        "this",
        "to",
        "us",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "you",
        "your",
    }
)


def tokenize(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9][a-z0-9_\-/]{1,}", text.lower())
    return [tok for tok in raw if tok not in STOPWORDS]


def _feature_vector(text: str, dims: int = 256) -> list[float]:
    """Deterministic L2-normalized word + character n-gram hash projection."""
    vec = [0.0] * dims
    tokens = tokenize(text)
    if not tokens:
        return vec
    features: list[str] = list(tokens)
    for tok in tokens:
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                features.append(f"c:{tok[i : i + 3]}")
    for i in range(len(tokens) - 1):
        features.append(f"b:{tokens[i]}_{tokens[i + 1]}")
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        bucket = val % dims
        sign = 1.0 if ((val >> 8) & 1) == 0 else -1.0
        vec[bucket] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [v / norm for v in vec]
    return vec


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class RagClient(ABC):
    """Unified interface for embedded or remote RAG retrieval."""

    @abstractmethod
    def index_documents(self, docs: list[KbDocument]) -> int: ...

    @abstractmethod
    def query(
        self,
        query_text: str,
        mode: SearchMode = "hybrid",
        top_k: int = 4,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]: ...


class EmbeddedRagClient(RagClient):
    """Zero-external-dependency Okapi BM25 + 256-dim vector RRF engine."""

    def __init__(
        self,
        chunk_strategy: ChunkStrategy = "heading_aware",
        bm25_k1: float = 1.5,
        bm25_b: float = 0.75,
        dims: int = 256,
    ) -> None:
        self.chunk_strategy = chunk_strategy
        self.bm25_k1 = bm25_k1
        self.bm25_b = bm25_b
        self.dims = dims
        self._chunks: list[KbChunk] = []
        self._tokens: list[list[str]] = []
        self._term_freqs: list[Counter[str]] = []
        self._doc_freqs: Counter[str] = Counter()
        self._avg_len: float = 1.0
        self._vectors: list[list[float]] = []

    def index_documents(self, docs: list[KbDocument]) -> int:
        self._chunks = chunk_documents(docs, strategy=self.chunk_strategy)
        self._tokens = [tokenize(f"{c.title} {c.section_path} {c.text}") for c in self._chunks]
        self._term_freqs = [Counter(toks) for toks in self._tokens]
        self._doc_freqs = Counter()
        for tf in self._term_freqs:
            for term in tf:
                self._doc_freqs[term] += 1
        self._avg_len = (
            sum(len(toks) for toks in self._tokens) / len(self._tokens) if self._tokens else 1.0
        )
        self._vectors = [
            _feature_vector(f"{c.title} {c.section_path} {c.text}", dims=self.dims)
            for c in self._chunks
        ]
        return len(self._chunks)

    def _bm25_scores(self, q_tokens: list[str]) -> list[float]:
        n_docs = len(self._chunks)
        scores = [0.0] * n_docs
        if n_docs == 0 or not q_tokens:
            return scores
        for i in range(n_docs):
            doc_len = len(self._tokens[i])
            tf_map = self._term_freqs[i]
            s = 0.0
            for term in q_tokens:
                freq = tf_map.get(term, 0)
                if freq == 0:
                    continue
                df = self._doc_freqs.get(term, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                denom = freq + self.bm25_k1 * (
                    1.0 - self.bm25_b + self.bm25_b * doc_len / self._avg_len
                )
                s += idf * (freq * (self.bm25_k1 + 1.0)) / denom
            scores[i] = s
        return scores

    def _vector_scores(self, query_text: str) -> list[float]:
        q_vec = _feature_vector(query_text, dims=self.dims)
        return [_cosine(q_vec, doc_vec) for doc_vec in self._vectors]

    def query(
        self,
        query_text: str,
        mode: SearchMode = "hybrid",
        top_k: int = 4,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]:
        if not self._chunks:
            return []
        q_tokens = tokenize(query_text)
        bm25 = self._bm25_scores(q_tokens)
        vec = self._vector_scores(query_text)

        if mode == "bm25":
            ranked = sorted(range(len(self._chunks)), key=lambda i: bm25[i], reverse=True)
            scored = [(i, bm25[i]) for i in ranked if bm25[i] > 0.0][:top_k]
        elif mode == "vector":
            ranked = sorted(range(len(self._chunks)), key=lambda i: vec[i], reverse=True)
            scored = [(i, vec[i]) for i in ranked if vec[i] > 0.0][:top_k]
        else:
            bm25_order = [
                i
                for i in sorted(range(len(self._chunks)), key=lambda i: bm25[i], reverse=True)
                if bm25[i] > 0.0
            ]
            vec_order = [
                i
                for i in sorted(range(len(self._chunks)), key=lambda i: vec[i], reverse=True)
                if vec[i] > 0.05
            ]
            rrf: dict[int, float] = {}
            for rank, idx in enumerate(bm25_order, start=1):
                rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (rrf_k + rank)
            for rank, idx in enumerate(vec_order, start=1):
                rrf[idx] = rrf.get(idx, 0.0) + 0.7 / (rrf_k + rank)
            scored = sorted(rrf.items(), key=lambda pair: pair[1], reverse=True)[:top_k]

        results: list[RetrievedChunk] = []
        for idx, fused_score in scored:
            chunk = self._chunks[idx]
            results.append(
                RetrievedChunk(
                    chunk_id=chunk.chunk_id,
                    doc_id=chunk.doc_id,
                    title=chunk.title,
                    section_path=chunk.section_path,
                    chunk_hash=chunk.chunk_hash,
                    text=chunk.text,
                    score=round(fused_score, 6),
                    bm25_score=round(bm25[idx], 4),
                    vector_score=round(vec[idx], 4),
                    citation=f"[{chunk.doc_id}#{chunk.section_path}]",
                )
            )
        return results


class RemoteRagClient(RagClient):
    """HTTP adapter targeting hybrid-rag-ingestion-kit (/api/ingest & /api/query)."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        namespace: str = "support-kb",
        timeout_seconds: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.namespace = namespace
        self._client = client or httpx.Client(timeout=timeout_seconds)

    def index_documents(self, docs: list[KbDocument]) -> int:
        ingested = 0
        headers = {"X-API-Key": self.api_key, "Content-Type": "application/json"}
        for doc in docs:
            payload = {
                "docId": doc.doc_id,
                "title": doc.title,
                "content": doc.content,
                "contentType": "markdown",
                "namespace": self.namespace,
                "tags": ["support-kb"],
            }
            resp = self._client.post(f"{self.base_url}/api/ingest", json=payload, headers=headers)
            resp.raise_for_status()
            ingested += 1
        return ingested

    def query(
        self,
        query_text: str,
        mode: SearchMode = "hybrid",
        top_k: int = 4,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]:
        payload = {
            "query": query_text,
            "mode": mode,
            "topK": top_k,
            "namespace": self.namespace,
            "rrfK": rrf_k,
            "lexicalWeight": 1.0,
            "vectorWeight": 0.7,
        }
        resp = self._client.post(f"{self.base_url}/api/query", json=payload)
        resp.raise_for_status()
        body = resp.json()
        hits = body.get("hits", [])
        results: list[RetrievedChunk] = []
        for idx, hit in enumerate(hits):
            doc_id = str(hit.get("docId", ""))
            section_path = str(hit.get("sectionPath", ""))
            chunk_hash = str(hit.get("chunkHash", ""))
            results.append(
                RetrievedChunk(
                    chunk_id=f"{doc_id}:{hit.get('chunkIndex', idx)}",
                    doc_id=doc_id,
                    title=str(hit.get("title", doc_id)),
                    section_path=section_path,
                    chunk_hash=chunk_hash,
                    text=str(hit.get("snippet", "")),
                    score=float(hit.get("rrfScore", 0.0)),
                    bm25_score=float(hit.get("bm25Score", 0.0)),
                    vector_score=float(hit.get("vectorScore", 0.0)),
                    citation=f"[{doc_id}#{section_path}]",
                )
            )
        return results
