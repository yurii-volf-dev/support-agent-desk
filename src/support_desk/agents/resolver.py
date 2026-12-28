"""Stage 3: Grounded resolver agent with abstention thresholds."""

from __future__ import annotations

from support_desk.adapters.llm_provider import LlmProvider
from support_desk.models import ResolutionDraft, RetrievedChunk


def run_resolver(
    provider: LlmProvider,
    subject: str,
    message: str,
    chunks: list[RetrievedChunk],
    min_score: float = 0.015,
    min_bm25: float = 2.0,
    min_vector: float = 0.12,
    strict_abstention: bool = True,
) -> ResolutionDraft:
    if not chunks:
        return ResolutionDraft(
            abstained=True,
            answer_text="",
            citations=[],
            confidence=0.0,
            provider_mode=provider.mode_name,
            model_name=provider.model_name,
            abstain_reason="No relevant documentation chunks retrieved.",
        )

    top = chunks[0]
    if strict_abstention:
        weak_lexical = top.bm25_score < min_bm25
        weak_vector = top.vector_score < min_vector
        if top.score < min_score or weak_lexical or weak_vector:
            return ResolutionDraft(
                abstained=True,
                answer_text="",
                citations=[],
                confidence=0.15,
                provider_mode=provider.mode_name,
                model_name=provider.model_name,
                abstain_reason=(
                    f"Low retrieval confidence (score={top.score:.4f}, "
                    f"bm25={top.bm25_score:.2f}, vector={top.vector_score:.3f})."
                ),
            )

    return provider.synthesize_answer(
        subject=subject,
        message=message,
        chunks=chunks,
        strict_grounding=strict_abstention,
    )
