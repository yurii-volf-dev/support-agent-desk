"""Stage 5: Escalation handoff builder and optional approval-engine bridge."""

from __future__ import annotations

import uuid

from support_desk.adapters.approval_client import ApprovalClient
from support_desk.models import (
    EscalationRecord,
    RetrievedChunk,
    TicketCategory,
    UrgencyLevel,
    utc_now_iso,
)


def create_escalation(
    ticket_id: str,
    subject: str,
    message: str,
    category: TicketCategory,
    urgency: UrgencyLevel,
    reason: str,
    retrieved_chunks: list[RetrievedChunk],
    approval_client: ApprovalClient | None = None,
) -> EscalationRecord:
    top_refs = ", ".join(c.citation for c in retrieved_chunks[:2]) or "none"
    snippet = message.strip().replace("\n", " ")[:220]
    handoff_summary = (
        f"[{urgency.upper()} / {category}] {subject} — {reason}. "
        f'Customer excerpt: "{snippet}". Closest docs: {top_refs}.'
    )
    approval_action_id = None
    if approval_client is not None and approval_client.enabled:
        approval_action_id = approval_client.submit_escalation_action(
            ticket_id=ticket_id,
            category=category,
            title=f"Escalate ticket {ticket_id}: {subject}",
            rationale=reason,
            payload={
                "category": category,
                "urgency": urgency,
                "closestDocs": [c.citation for c in retrieved_chunks[:2]],
            },
        )

    return EscalationRecord(
        id=f"esc_{uuid.uuid4().hex[:12]}",
        ticket_id=ticket_id,
        status="pending_human",
        reason=reason,
        urgency=urgency,
        category=category,
        handoff_summary=handoff_summary,
        approval_action_id=approval_action_id,
        created_at=utc_now_iso(),
    )
