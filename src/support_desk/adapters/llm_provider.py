"""Pluggable LLM provider layer with offline $0 replay mode and live REST adapters."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod

import httpx

from support_desk.adapters.rag_client import tokenize
from support_desk.config import Settings
from support_desk.models import ResolutionDraft, RetrievedChunk


class LlmProvider(ABC):
    mode_name: str
    model_name: str

    @abstractmethod
    def synthesize_answer(
        self,
        subject: str,
        message: str,
        chunks: list[RetrievedChunk],
        strict_grounding: bool = True,
    ) -> ResolutionDraft: ...


class ReplayProvider(LlmProvider):
    """Deterministic grounded extractive synthesizer for offline demos & CI ($0 cost)."""

    mode_name = "replay"
    model_name = "deterministic-replay-v1"

    def synthesize_answer(
        self,
        subject: str,
        message: str,
        chunks: list[RetrievedChunk],
        strict_grounding: bool = True,
    ) -> ResolutionDraft:
        if not chunks:
            return ResolutionDraft(
                abstained=True,
                answer_text="",
                citations=[],
                confidence=0.0,
                provider_mode=self.mode_name,
                model_name=self.model_name,
                estimated_cost_usd=0.0,
                abstain_reason="No documentation chunks matched the query.",
            )

        query_terms = set(tokenize(f"{subject} {message}"))
        selected_lines: list[str] = []
        used_citations: list[str] = []
        for chunk in chunks[:2]:
            sentences = _split_sentences(chunk.text)
            best_sents = sorted(
                sentences,
                key=lambda s: _sentence_score(s, query_terms),
                reverse=True,
            )[:3]
            best_sents = [s for s in best_sents if s.strip()]
            if not best_sents:
                continue
            excerpt = " ".join(best_sents).strip()
            citation = chunk.citation
            if citation not in used_citations:
                used_citations.append(citation)
            selected_lines.append(f"{excerpt} {citation}")

        if not selected_lines:
            return ResolutionDraft(
                abstained=True,
                answer_text="",
                citations=[],
                confidence=0.0,
                provider_mode=self.mode_name,
                model_name=self.model_name,
                estimated_cost_usd=0.0,
                abstain_reason="Retrieved passages lacked usable factual sentences.",
            )

        answer = "\n".join(selected_lines)
        confidence = min(0.95, 0.55 + 0.1 * len(used_citations))
        if not strict_grounding and not used_citations:
            confidence = 0.4
        return ResolutionDraft(
            abstained=False,
            answer_text=answer,
            citations=used_citations,
            confidence=round(confidence, 3),
            provider_mode=self.mode_name,
            model_name=self.model_name,
            estimated_cost_usd=0.0,
        )


def _split_sentences(text: str) -> list[str]:
    lines = []
    for raw_line in text.splitlines():
        cleaned = raw_line.strip().lstrip("-* ").strip()
        if not cleaned or len(cleaned) < 12:
            continue
        parts = re.split(r"(?<=[.!?])\s+", cleaned)
        for p in parts:
            if len(p.strip()) >= 12:
                lines.append(p.strip())
    return lines


def _sentence_score(sentence: str, query_terms: set[str]) -> float:
    if not query_terms:
        return 0.0
    s_terms = set(tokenize(sentence))
    if not s_terms:
        return 0.0
    overlap = len(query_terms & s_terms)
    return overlap / math_sqrt(len(s_terms))


def math_sqrt(val: int) -> float:
    return val**0.5 if val > 0 else 1.0


def _build_grounded_prompt(subject: str, message: str, chunks: list[RetrievedChunk]) -> str:
    context = "\n\n".join(f"Source {c.citation}:\n{c.text}" for c in chunks)
    return (
        "You are a technical support resolver. Answer ONLY using the provided documentation "
        "sources. Cite every factual statement inline using exact [doc_id#section_path] tokens. "
        "If the sources do not answer the question, respond strictly with ABSTAIN.\n\n"
        f"Ticket Subject: {subject}\n"
        f"Ticket Message: {message}\n\n"
        f"Documentation Sources:\n{context}\n"
    )


def _extract_citations(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\[[^\]]+#[^\]]+\]", text)))


class GeminiProvider(LlmProvider):
    """Live Google Gemini REST adapter (requires GEMINI_API_KEY)."""

    mode_name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self.api_key = api_key
        self.model_name = model

    def synthesize_answer(
        self,
        subject: str,
        message: str,
        chunks: list[RetrievedChunk],
        strict_grounding: bool = True,
    ) -> ResolutionDraft:
        prompt = _build_grounded_prompt(subject, message, chunks)
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent"
        )
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                url,
                headers={"x-goog-api-key": self.api_key},
                json={"contents": [{"parts": [{"text": prompt}]}]},
            )
            resp.raise_for_status()
            data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        if text.upper().startswith("ABSTAIN"):
            return ResolutionDraft(
                abstained=True,
                answer_text="",
                citations=[],
                confidence=0.2,
                provider_mode=self.mode_name,
                model_name=self.model_name,
                abstain_reason="Model abstained due to insufficient documentation evidence.",
            )
        usage = data.get("usageMetadata", {})
        est_cost = (
            int(usage.get("promptTokenCount", 0)) * 0.0000003
            + int(usage.get("candidatesTokenCount", 0)) * 0.0000025
        )
        return ResolutionDraft(
            abstained=False,
            answer_text=text,
            citations=_extract_citations(text),
            confidence=0.82,
            provider_mode=self.mode_name,
            model_name=self.model_name,
            estimated_cost_usd=round(est_cost, 6),
        )


class AnthropicProvider(LlmProvider):
    """Live Anthropic Messages REST adapter (requires ANTHROPIC_API_KEY)."""

    mode_name = "anthropic"

    def __init__(self, api_key: str, model: str = "claude-sonnet-4-20250514") -> None:
        self.api_key = api_key
        self.model_name = model

    def synthesize_answer(
        self,
        subject: str,
        message: str,
        chunks: list[RetrievedChunk],
        strict_grounding: bool = True,
    ) -> ResolutionDraft:
        prompt = _build_grounded_prompt(subject, message, chunks)
        with httpx.Client(timeout=25.0) as client:
            resp = client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": self.model_name,
                    "max_tokens": 512,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            data = resp.json()
        text = data["content"][0]["text"].strip()
        if text.upper().startswith("ABSTAIN"):
            return ResolutionDraft(
                abstained=True,
                answer_text="",
                citations=[],
                confidence=0.2,
                provider_mode=self.mode_name,
                model_name=self.model_name,
                abstain_reason="Model abstained due to insufficient documentation evidence.",
            )
        usage = data.get("usage", {})
        est_cost = (
            int(usage.get("input_tokens", 0)) * 0.000003
            + int(usage.get("output_tokens", 0)) * 0.000015
        )
        return ResolutionDraft(
            abstained=False,
            answer_text=text,
            citations=_extract_citations(text),
            confidence=0.86,
            provider_mode=self.mode_name,
            model_name=self.model_name,
            estimated_cost_usd=round(est_cost, 6),
        )


class OpenAICompatibleProvider(LlmProvider):
    """Live OpenAI-compatible chat completions adapter (requires OPENAI_API_KEY)."""

    mode_name = "openai_compatible"

    def __init__(self, api_key: str, base_url: str, model: str = "gpt-4o-mini") -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model_name = model

    def synthesize_answer(
        self,
        subject: str,
        message: str,
        chunks: list[RetrievedChunk],
        strict_grounding: bool = True,
    ) -> ResolutionDraft:
        prompt = _build_grounded_prompt(subject, message, chunks)
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model_name,
                    "temperature": 0.1,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            data = resp.json()
        text = data["choices"][0]["message"]["content"].strip()
        if text.upper().startswith("ABSTAIN"):
            return ResolutionDraft(
                abstained=True,
                answer_text="",
                citations=[],
                confidence=0.2,
                provider_mode=self.mode_name,
                model_name=self.model_name,
                abstain_reason="Model abstained due to insufficient documentation evidence.",
            )
        usage = data.get("usage", {})
        est_cost = (
            int(usage.get("prompt_tokens", 0)) * 0.00000015
            + int(usage.get("completion_tokens", 0)) * 0.0000006
        )
        return ResolutionDraft(
            abstained=False,
            answer_text=text,
            citations=_extract_citations(text),
            confidence=0.84,
            provider_mode=self.mode_name,
            model_name=self.model_name,
            estimated_cost_usd=round(est_cost, 6),
        )


def build_provider(settings: Settings) -> LlmProvider:
    if settings.provider_mode == "gemini" and settings.gemini_api_key:
        return GeminiProvider(api_key=settings.gemini_api_key, model=settings.gemini_model)
    if settings.provider_mode == "anthropic" and settings.anthropic_api_key:
        return AnthropicProvider(api_key=settings.anthropic_api_key, model=settings.anthropic_model)
    if settings.provider_mode == "openai_compatible" and settings.openai_api_key:
        return OpenAICompatibleProvider(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=settings.openai_model,
        )
    return ReplayProvider()
