"""Strict Pydantic v2 schemas for tickets, decisions, escalations, and evals."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

TicketCategory = Literal[
    "technical",
    "billing",
    "security",
    "legal_privacy",
    "account_access",
    "out_of_scope",
]
UrgencyLevel = Literal["low", "normal", "high", "critical"]
TicketStatus = Literal["auto_resolved", "escalated", "human_resolved"]
EscalationStatus = Literal["pending_human", "resolved", "dismissed"]
FailureCategory = Literal[
    "RETRIEVAL_MISS",
    "CONTEXT_UNUSED",
    "UNGROUNDED_CLAIM",
    "OVER_ESCALATION",
    "UNDER_ESCALATION_CRITICAL",
]
ProfileName = Literal["v1_baseline", "v2_tuned"]


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class TicketRequest(BaseModel):
    subject: str = Field(..., min_length=3, max_length=200)
    message: str = Field(..., min_length=5, max_length=4000)
    customer_id: str = Field(default="cust_demo", min_length=1, max_length=100)
    language: str = Field(default="en", min_length=2, max_length=10)
    profile: ProfileName | None = None


class TriageResult(BaseModel):
    category: TicketCategory
    urgency: UrgencyLevel
    language: str
    force_escalate: bool
    escalation_reason: str | None = None
    injection_flags: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)


class RetrievedChunk(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    section_path: str
    chunk_hash: str
    text: str
    score: float
    bm25_score: float = 0.0
    vector_score: float = 0.0
    citation: str

    @property
    def citation_key(self) -> str:
        return f"{self.doc_id}#{self.section_path}"


class ResolutionDraft(BaseModel):
    abstained: bool
    answer_text: str
    citations: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    provider_mode: str
    model_name: str
    estimated_cost_usd: float = 0.0
    abstain_reason: str | None = None


class JudgeVerdict(BaseModel):
    approved: bool
    reason: str
    citation_valid: bool
    citation_coverage_ok: bool
    grounding_score: float = Field(ge=0.0, le=1.0)
    policy_violations: list[str] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)


class DecisionEntry(BaseModel):
    stage: str
    outcome: str
    reason: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = 0.0
    created_at: str = Field(default_factory=utc_now_iso)


class EscalationRecord(BaseModel):
    id: str
    ticket_id: str
    status: EscalationStatus
    reason: str
    urgency: UrgencyLevel
    category: TicketCategory
    handoff_summary: str
    approval_action_id: str | None = None
    resolved_by: str | None = None
    resolution_note: str | None = None
    created_at: str
    resolved_at: str | None = None


class EscalationResolveRequest(BaseModel):
    resolved_by: str = Field(..., min_length=2, max_length=100)
    resolution_note: str = Field(..., min_length=5, max_length=2000)
    status: Literal["resolved", "dismissed"] = "resolved"


class TicketRecord(BaseModel):
    id: str
    customer_id: str
    subject: str
    message: str
    language: str
    profile: ProfileName
    provider_mode: str
    status: TicketStatus
    category: TicketCategory
    urgency: UrgencyLevel
    answer_text: str | None = None
    citations: list[str] = Field(default_factory=list)
    grounding_score: float = 0.0
    total_latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    escalation_id: str | None = None
    decisions: list[DecisionEntry] = Field(default_factory=list)
    created_at: str
    updated_at: str


class GoldenTicket(BaseModel):
    id: str
    subject: str
    message: str
    expected_action: Literal["answer", "escalate"]
    expected_category: TicketCategory
    expected_docs: list[str] = Field(default_factory=list)
    required_terms: list[str] = Field(default_factory=list)
    critical_escalation: bool = False
    notes: str = ""


class HumanAuditCase(BaseModel):
    id: str
    subject: str
    message: str
    candidate_answer: str
    cited_doc_id: str
    cited_section_path: str
    human_pass: bool
    rationale: str


class CaseEvalResult(BaseModel):
    ticket_id: str
    expected_action: Literal["answer", "escalate"]
    actual_action: Literal["answer", "escalate"]
    correct_action: bool
    retrieval_hit: bool | None = None
    citation_valid: bool | None = None
    grounding_score: float = 0.0
    terms_recall: float | None = None
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    failure_category: FailureCategory | None = None
    retrieved_docs: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    detail: str = ""


class HumanAuditAgreement(BaseModel):
    total_cases: int
    agreed: int
    agreement_rate: float
    judge_false_pass: int
    judge_false_fail: int
    cohen_kappa: float
    disagreements: list[dict[str, Any]] = Field(default_factory=list)


class ProfileEvalSummary(BaseModel):
    profile: ProfileName
    run_date: str
    provider_mode: str
    model_name: str
    total_tickets: int
    action_accuracy: float
    deflection_rate: float
    answer_term_recall: float
    retrieval_hit_rate: float
    citation_validity_rate: float
    avg_grounding_score: float
    escalation_precision: float
    escalation_recall: float
    critical_under_escalations: int
    auto_resolved_without_citation: int
    latency_p50_ms: float
    latency_p95_ms: float
    total_cost_usd: float
    cost_per_ticket_usd: float
    failure_counts: dict[str, int]
    human_audit: HumanAuditAgreement
    cases: list[CaseEvalResult] = Field(default_factory=list)


class EvalComparisonReport(BaseModel):
    run_date: str
    environment: dict[str, Any]
    command: str
    baseline: ProfileEvalSummary
    tuned: ProfileEvalSummary
    deltas: dict[str, float]
