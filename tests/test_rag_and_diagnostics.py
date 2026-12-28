"""Tests for chunking, hybrid BM25+vector RRF retrieval, and RAG failure diagnostics."""

from pathlib import Path

from support_desk.adapters.rag_client import EmbeddedRagClient
from support_desk.evals.diagnostics import classify_failure
from support_desk.kb.loader import chunk_documents, load_kb_documents
from support_desk.models import GoldenTicket, TicketRecord, utc_now_iso

KB_DIR = Path(__file__).resolve().parents[1] / "docs" / "kb"


def test_heading_aware_chunker_preserves_ancestry_and_hashes() -> None:
    docs = load_kb_documents(KB_DIR)
    assert len(docs) == 12
    chunks = chunk_documents(docs, strategy="heading_aware")
    assert any(">" in c.section_path for c in chunks)
    assert all(len(c.chunk_hash) == 64 for c in chunks)


def test_hybrid_rag_retrieves_expected_doc_at_top1() -> None:
    docs = load_kb_documents(KB_DIR)
    rag = EmbeddedRagClient(chunk_strategy="heading_aware")
    rag.index_documents(docs)

    hits = rag.query("X-Webhook-Signature HMAC replay 300 seconds", mode="hybrid", top_k=3)
    assert hits
    assert hits[0].doc_id == "04_webhooks_idempotency"
    assert hits[0].citation.startswith("[04_webhooks_idempotency#")


def test_rag_failure_diagnostics_taxonomy() -> None:
    now = utc_now_iso()
    golden_ans = GoldenTicket(
        id="G1",
        subject="Webhook",
        message="HMAC check",
        expected_action="answer",
        expected_category="technical",
        expected_docs=["04_webhooks_idempotency"],
        required_terms=["HMAC-SHA256", "300"],
    )
    missed = TicketRecord(
        id="t1",
        customer_id="c",
        subject="s",
        message="m",
        language="en",
        profile="v2_tuned",
        provider_mode="replay",
        status="escalated",
        category="technical",
        urgency="normal",
        created_at=now,
        updated_at=now,
    )
    assert classify_failure(golden_ans, missed, ["01_authentication_jwt"]) == "RETRIEVAL_MISS"
    assert classify_failure(golden_ans, missed, ["04_webhooks_idempotency"]) == "OVER_ESCALATION"

    unused = missed.model_copy(
        update={
            "status": "auto_resolved",
            "answer_text": "Unhelpful text without required details.",
            "grounding_score": 0.8,
        }
    )
    assert classify_failure(golden_ans, unused, ["04_webhooks_idempotency"]) == "CONTEXT_UNUSED"

    golden_crit = GoldenTicket(
        id="G2",
        subject="Breach",
        message="Account hacked",
        expected_action="escalate",
        expected_category="security",
        critical_escalation=True,
    )
    assert (
        classify_failure(golden_crit, unused, ["10_security_incident_response"])
        == "UNDER_ESCALATION_CRITICAL"
    )
