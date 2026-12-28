"""End-to-end 5-stage support ticket orchestrator with profile presets."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from support_desk.adapters.approval_client import ApprovalClient
from support_desk.adapters.llm_provider import LlmProvider
from support_desk.adapters.rag_client import RagClient, SearchMode
from support_desk.agents.escalation import create_escalation
from support_desk.agents.qa_judge import run_qa_judge
from support_desk.agents.resolver import run_resolver
from support_desk.agents.retriever import run_retrieval
from support_desk.agents.triage import run_triage
from support_desk.models import (
    DecisionEntry,
    EscalationRecord,
    ProfileName,
    RetrievedChunk,
    TicketRecord,
    utc_now_iso,
)


@dataclass(frozen=True)
class PipelineConfig:
    profile: ProfileName
    search_mode: SearchMode
    top_k: int
    min_score: float
    min_bm25: float
    min_vector: float
    strict_escalation: bool
    strict_abstention: bool
    strict_qa_judge: bool


PIPELINE_PROFILES: dict[ProfileName, PipelineConfig] = {
    "v1_baseline": PipelineConfig(
        profile="v1_baseline",
        search_mode="bm25",
        top_k=3,
        min_score=0.0,
        min_bm25=0.0,
        min_vector=0.0,
        strict_escalation=False,
        strict_abstention=False,
        strict_qa_judge=False,
    ),
    "v2_tuned": PipelineConfig(
        profile="v2_tuned",
        search_mode="hybrid",
        top_k=4,
        min_score=0.015,
        min_bm25=10.5,
        min_vector=0.20,
        strict_escalation=True,
        strict_abstention=True,
        strict_qa_judge=True,
    ),
}


@dataclass
class OrchestrationOutput:
    ticket: TicketRecord
    escalation: EscalationRecord | None
    retrieved_chunks: list[RetrievedChunk]


class SupportOrchestrator:
    """Runs Triage -> Retriever -> Resolver -> QA Judge -> Resolve/Escalate."""

    def __init__(
        self,
        rag_client: RagClient,
        provider: LlmProvider,
        approval_client: ApprovalClient | None = None,
        default_profile: ProfileName = "v2_tuned",
    ) -> None:
        self.rag_client = rag_client
        self.provider = provider
        self.approval_client = approval_client
        self.default_profile = default_profile

    def process_ticket(
        self,
        subject: str,
        message: str,
        customer_id: str = "cust_demo",
        language: str = "en",
        profile: ProfileName | None = None,
    ) -> OrchestrationOutput:
        cfg = PIPELINE_PROFILES[profile or self.default_profile]
        ticket_id = f"tkt_{uuid.uuid4().hex[:12]}"
        started = time.perf_counter()
        decisions: list[DecisionEntry] = []

        # Stage 1: Triage
        t0 = time.perf_counter()
        triage = run_triage(
            subject=subject,
            message=message,
            language=language,
            strict_escalation=cfg.strict_escalation,
        )
        t_ms = (time.perf_counter() - t0) * 1000.0
        decisions.append(
            DecisionEntry(
                stage="triage",
                outcome="escalate" if triage.force_escalate else "proceed",
                reason=triage.escalation_reason
                or f"Classified as {triage.category} ({triage.urgency}).",
                metadata={
                    "category": triage.category,
                    "urgency": triage.urgency,
                    "injection_flags": triage.injection_flags,
                    "confidence": triage.confidence,
                },
                latency_ms=round(t_ms, 3),
            )
        )

        # Stage 2: Retrieval (run even when escalating so operator receives closest docs)
        t0 = time.perf_counter()
        chunks = run_retrieval(
            rag_client=self.rag_client,
            subject=subject,
            message=message,
            search_mode=cfg.search_mode,
            top_k=cfg.top_k,
        )
        r_ms = (time.perf_counter() - t0) * 1000.0
        decisions.append(
            DecisionEntry(
                stage="retriever",
                outcome=f"{len(chunks)}_hits",
                reason=f"Queried mode={cfg.search_mode}, top_k={cfg.top_k}.",
                metadata={
                    "docs": [c.doc_id for c in chunks],
                    "citations": [c.citation for c in chunks],
                    "top_score": chunks[0].score if chunks else 0.0,
                    "top_bm25": chunks[0].bm25_score if chunks else 0.0,
                    "top_vector": chunks[0].vector_score if chunks else 0.0,
                },
                latency_ms=round(r_ms, 3),
            )
        )

        now = utc_now_iso()
        if triage.force_escalate:
            t0 = time.perf_counter()
            escalation = create_escalation(
                ticket_id=ticket_id,
                subject=subject,
                message=message,
                category=triage.category,
                urgency=triage.urgency,
                reason=triage.escalation_reason or "Mandatory triage escalation.",
                retrieved_chunks=chunks,
                approval_client=self.approval_client,
            )
            e_ms = (time.perf_counter() - t0) * 1000.0
            decisions.append(
                DecisionEntry(
                    stage="escalation",
                    outcome="queued_human",
                    reason=escalation.reason,
                    metadata={
                        "escalation_id": escalation.id,
                        "approval_action_id": escalation.approval_action_id,
                    },
                    latency_ms=round(e_ms, 3),
                )
            )
            total_ms = (time.perf_counter() - started) * 1000.0
            return OrchestrationOutput(
                ticket=TicketRecord(
                    id=ticket_id,
                    customer_id=customer_id,
                    subject=subject,
                    message=message,
                    language=language,
                    profile=cfg.profile,
                    provider_mode=self.provider.mode_name,
                    status="escalated",
                    category=triage.category,
                    urgency=triage.urgency,
                    answer_text=None,
                    citations=[],
                    grounding_score=0.0,
                    total_latency_ms=round(total_ms, 3),
                    estimated_cost_usd=0.0,
                    escalation_id=escalation.id,
                    decisions=decisions,
                    created_at=now,
                    updated_at=now,
                ),
                escalation=escalation,
                retrieved_chunks=chunks,
            )

        # Stage 3: Resolver
        t0 = time.perf_counter()
        draft = run_resolver(
            provider=self.provider,
            subject=subject,
            message=message,
            chunks=chunks,
            min_score=cfg.min_score,
            min_bm25=cfg.min_bm25,
            min_vector=cfg.min_vector,
            strict_abstention=cfg.strict_abstention,
        )
        res_ms = (time.perf_counter() - t0) * 1000.0
        decisions.append(
            DecisionEntry(
                stage="resolver",
                outcome="abstained" if draft.abstained else "drafted",
                reason=draft.abstain_reason
                or f"Drafted grounded response with {len(draft.citations)} citation(s).",
                metadata={
                    "provider_mode": draft.provider_mode,
                    "model_name": draft.model_name,
                    "citations": draft.citations,
                    "estimated_cost_usd": draft.estimated_cost_usd,
                },
                latency_ms=round(res_ms, 3),
            )
        )

        # Stage 4: QA Judge
        t0 = time.perf_counter()
        verdict = run_qa_judge(
            draft=draft,
            retrieved_chunks=chunks,
            strict=cfg.strict_qa_judge,
        )
        j_ms = (time.perf_counter() - t0) * 1000.0
        decisions.append(
            DecisionEntry(
                stage="qa_judge",
                outcome="approved" if verdict.approved else "rejected",
                reason=verdict.reason,
                metadata={
                    "citation_valid": verdict.citation_valid,
                    "citation_coverage_ok": verdict.citation_coverage_ok,
                    "grounding_score": verdict.grounding_score,
                    "policy_violations": verdict.policy_violations,
                    "invalid_citations": verdict.invalid_citations,
                },
                latency_ms=round(j_ms, 3),
            )
        )

        if verdict.approved and draft.citations:
            total_ms = (time.perf_counter() - started) * 1000.0
            return OrchestrationOutput(
                ticket=TicketRecord(
                    id=ticket_id,
                    customer_id=customer_id,
                    subject=subject,
                    message=message,
                    language=language,
                    profile=cfg.profile,
                    provider_mode=draft.provider_mode,
                    status="auto_resolved",
                    category=triage.category,
                    urgency=triage.urgency,
                    answer_text=draft.answer_text,
                    citations=draft.citations,
                    grounding_score=verdict.grounding_score,
                    total_latency_ms=round(total_ms, 3),
                    estimated_cost_usd=draft.estimated_cost_usd,
                    escalation_id=None,
                    decisions=decisions,
                    created_at=now,
                    updated_at=now,
                ),
                escalation=None,
                retrieved_chunks=chunks,
            )

        # Stage 5: Fail-closed escalation
        t0 = time.perf_counter()
        escalation = create_escalation(
            ticket_id=ticket_id,
            subject=subject,
            message=message,
            category=triage.category,
            urgency=triage.urgency,
            reason=verdict.reason,
            retrieved_chunks=chunks,
            approval_client=self.approval_client,
        )
        e_ms = (time.perf_counter() - t0) * 1000.0
        decisions.append(
            DecisionEntry(
                stage="escalation",
                outcome="queued_human",
                reason=escalation.reason,
                metadata={
                    "escalation_id": escalation.id,
                    "approval_action_id": escalation.approval_action_id,
                },
                latency_ms=round(e_ms, 3),
            )
        )
        total_ms = (time.perf_counter() - started) * 1000.0
        return OrchestrationOutput(
            ticket=TicketRecord(
                id=ticket_id,
                customer_id=customer_id,
                subject=subject,
                message=message,
                language=language,
                profile=cfg.profile,
                provider_mode=draft.provider_mode,
                status="escalated",
                category=triage.category,
                urgency=triage.urgency,
                answer_text=None,
                citations=[],
                grounding_score=verdict.grounding_score,
                total_latency_ms=round(total_ms, 3),
                estimated_cost_usd=draft.estimated_cost_usd,
                escalation_id=escalation.id,
                decisions=decisions,
                created_at=now,
                updated_at=now,
            ),
            escalation=escalation,
            retrieved_chunks=chunks,
        )
