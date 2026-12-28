"""Stage 2: Retriever agent querying the configured RAG backend."""

from __future__ import annotations

from support_desk.adapters.rag_client import RagClient, SearchMode
from support_desk.models import RetrievedChunk


def run_retrieval(
    rag_client: RagClient,
    subject: str,
    message: str,
    search_mode: SearchMode = "hybrid",
    top_k: int = 4,
) -> list[RetrievedChunk]:
    query_text = f"{subject}. {message}"
    return rag_client.query(query_text=query_text, mode=search_mode, top_k=top_k)
