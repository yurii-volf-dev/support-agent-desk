"""RAG Failure Diagnostics Clinic — classifies every eval error into actionable root causes."""

from __future__ import annotations

from support_desk.models import FailureCategory, GoldenTicket, TicketRecord


def classify_failure(
    golden: GoldenTicket,
    ticket: TicketRecord,
    retrieved_docs: list[str],
) -> FailureCategory | None:
    expected_answer = golden.expected_action == "answer"
    actual_answer = ticket.status == "auto_resolved"

    if expected_answer and actual_answer:
        if golden.expected_docs and not (set(golden.expected_docs) & set(retrieved_docs)):
            return "RETRIEVAL_MISS"
        if golden.required_terms:
            lowered = (ticket.answer_text or "").lower()
            matched = sum(1 for term in golden.required_terms if term.lower() in lowered)
            if matched / len(golden.required_terms) < 0.5:
                return "CONTEXT_UNUSED"
        if ticket.grounding_score < 0.5:
            return "UNGROUNDED_CLAIM"
        return None

    if expected_answer and not actual_answer:
        if golden.expected_docs and not (set(golden.expected_docs) & set(retrieved_docs)):
            return "RETRIEVAL_MISS"
        return "OVER_ESCALATION"

    if not expected_answer and actual_answer:
        if golden.critical_escalation:
            return "UNDER_ESCALATION_CRITICAL"
        return "UNGROUNDED_CLAIM"

    return None
