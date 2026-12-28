"""Real PostgreSQL integration tests (skipped unless TEST_DATABASE_URL is configured)."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from support_desk.adapters.llm_provider import ReplayProvider
from support_desk.adapters.rag_client import EmbeddedRagClient
from support_desk.agents.orchestrator import SupportOrchestrator
from support_desk.db import EscalationConflictError, SupportRepository
from support_desk.kb.loader import load_kb_documents

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest.mark.skipif(not TEST_DB_URL, reason="TEST_DATABASE_URL not set")
def test_postgres_persistence_and_atomic_concurrent_resolve() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    repo = SupportRepository(TEST_DB_URL)
    repo.initialize()
    assert repo.ping() is True

    rag = EmbeddedRagClient(chunk_strategy="heading_aware")
    rag.index_documents(load_kb_documents(repo_root / "docs" / "kb"))
    orch = SupportOrchestrator(rag_client=rag, provider=ReplayProvider())

    out = orch.process_ticket(
        subject="Active account takeover alert",
        message="We suspect unauthorized access and leaked production credentials.",
    )
    assert out.escalation is not None
    repo.save_ticket_result(out.ticket, out.escalation)

    fetched = repo.get_ticket(out.ticket.id)
    assert fetched is not None
    assert fetched.status == "escalated"

    esc_id = out.escalation.id

    def attempt_resolve(worker_idx: int) -> str:
        local_repo = SupportRepository(TEST_DB_URL)
        try:
            local_repo.resolve_escalation(
                escalation_id=esc_id,
                resolved_by=f"worker_{worker_idx}",
                resolution_note=f"Concurrent resolution attempt {worker_idx}",
            )
            return "resolved"
        except EscalationConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(attempt_resolve, range(6)))

    assert outcomes.count("resolved") == 1
    assert outcomes.count("conflict") == 5
