"""Dual-backend persistence (PostgreSQL via psycopg3 and SQLite for local dev/tests)."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row

from support_desk.models import (
    DecisionEntry,
    EscalationRecord,
    TicketRecord,
    utc_now_iso,
)

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    message TEXT NOT NULL,
    language TEXT NOT NULL,
    profile TEXT NOT NULL,
    provider_mode TEXT NOT NULL,
    status TEXT NOT NULL,
    category TEXT NOT NULL,
    urgency TEXT NOT NULL,
    answer_text TEXT,
    citations_json TEXT NOT NULL,
    grounding_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    total_latency_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    escalation_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_decisions (
    id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    stage TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reason TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    latency_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_ticket ON agent_decisions(ticket_id, seq);

CREATE TABLE IF NOT EXISTS escalations (
    id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL UNIQUE REFERENCES tickets(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    urgency TEXT NOT NULL,
    category TEXT NOT NULL,
    handoff_summary TEXT NOT NULL,
    approval_action_id TEXT,
    resolved_by TEXT,
    resolution_note TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_escalations_status ON escalations(status, created_at);

CREATE TABLE IF NOT EXISTS eval_runs (
    id TEXT PRIMARY KEY,
    run_date TEXT NOT NULL,
    profile TEXT NOT NULL,
    provider_mode TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

SQLITE_SCHEMA = POSTGRES_SCHEMA.replace("DOUBLE PRECISION", "REAL")


class EscalationConflictError(Exception):
    """Raised when an escalation was already resolved or dismissed."""


class SupportRepository:
    """Thread-safe repository supporting PostgreSQL and SQLite with atomic escalation locks."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.is_postgres = database_url.startswith(("postgresql://", "postgres://"))
        self._lock = threading.Lock()
        self._sqlite_conn: sqlite3.Connection | None = None
        if not self.is_postgres:
            path = self._sqlite_path(database_url)
            self._sqlite_conn = sqlite3.connect(path, check_same_thread=False)
            self._sqlite_conn.row_factory = sqlite3.Row
            self._sqlite_conn.execute("PRAGMA foreign_keys = ON;")
            self._sqlite_conn.execute("PRAGMA journal_mode = WAL;")

    @staticmethod
    def _sqlite_path(database_url: str) -> str:
        if database_url in ("sqlite:///:memory:", ":memory:"):
            return ":memory:"
        if database_url.startswith("sqlite:///"):
            return database_url[len("sqlite:///") :]
        return database_url

    @contextmanager
    def _pg_conn(self) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            yield conn

    def initialize(self) -> None:
        if self.is_postgres:
            with self._pg_conn() as conn:
                conn.execute(POSTGRES_SCHEMA)
                conn.commit()
        else:
            assert self._sqlite_conn is not None
            with self._lock:
                self._sqlite_conn.executescript(SQLITE_SCHEMA)
                self._sqlite_conn.commit()

    def ping(self) -> bool:
        try:
            if self.is_postgres:
                with self._pg_conn() as conn:
                    conn.execute("SELECT 1")
            else:
                assert self._sqlite_conn is not None
                with self._lock:
                    self._sqlite_conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

    def close(self) -> None:
        if self._sqlite_conn is not None:
            with self._lock:
                self._sqlite_conn.close()
                self._sqlite_conn = None

    def save_ticket_result(
        self,
        ticket: TicketRecord,
        escalation: EscalationRecord | None = None,
    ) -> None:
        citations_json = json.dumps(ticket.citations)
        if self.is_postgres:
            with self._pg_conn() as conn, conn.transaction():
                conn.execute(
                    """
                    INSERT INTO tickets (
                        id, customer_id, subject, message, language, profile, provider_mode,
                        status, category, urgency, answer_text, citations_json,
                        grounding_score, total_latency_ms, estimated_cost_usd, escalation_id,
                        created_at, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        ticket.id,
                        ticket.customer_id,
                        ticket.subject,
                        ticket.message,
                        ticket.language,
                        ticket.profile,
                        ticket.provider_mode,
                        ticket.status,
                        ticket.category,
                        ticket.urgency,
                        ticket.answer_text,
                        citations_json,
                        ticket.grounding_score,
                        ticket.total_latency_ms,
                        ticket.estimated_cost_usd,
                        ticket.escalation_id,
                        ticket.created_at,
                        ticket.updated_at,
                    ),
                )
                for idx, decision in enumerate(ticket.decisions):
                    conn.execute(
                        """
                        INSERT INTO agent_decisions (
                            id, ticket_id, seq, stage, outcome, reason, metadata_json,
                            latency_ms, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            f"dec_{uuid.uuid4().hex[:12]}",
                            ticket.id,
                            idx,
                            decision.stage,
                            decision.outcome,
                            decision.reason,
                            json.dumps(decision.metadata),
                            decision.latency_ms,
                            decision.created_at,
                        ),
                    )
                if escalation is not None:
                    conn.execute(
                        """
                        INSERT INTO escalations (
                            id, ticket_id, status, reason, urgency, category, handoff_summary,
                            approval_action_id, resolved_by, resolution_note,
                            created_at, resolved_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            escalation.id,
                            escalation.ticket_id,
                            escalation.status,
                            escalation.reason,
                            escalation.urgency,
                            escalation.category,
                            escalation.handoff_summary,
                            escalation.approval_action_id,
                            escalation.resolved_by,
                            escalation.resolution_note,
                            escalation.created_at,
                            escalation.resolved_at,
                        ),
                    )
            return

        assert self._sqlite_conn is not None
        with self._lock:
            try:
                self._sqlite_conn.execute(
                    """
                    INSERT INTO tickets (
                        id, customer_id, subject, message, language, profile, provider_mode,
                        status, category, urgency, answer_text, citations_json,
                        grounding_score, total_latency_ms, estimated_cost_usd, escalation_id,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ticket.id,
                        ticket.customer_id,
                        ticket.subject,
                        ticket.message,
                        ticket.language,
                        ticket.profile,
                        ticket.provider_mode,
                        ticket.status,
                        ticket.category,
                        ticket.urgency,
                        ticket.answer_text,
                        citations_json,
                        ticket.grounding_score,
                        ticket.total_latency_ms,
                        ticket.estimated_cost_usd,
                        ticket.escalation_id,
                        ticket.created_at,
                        ticket.updated_at,
                    ),
                )
                for idx, decision in enumerate(ticket.decisions):
                    self._sqlite_conn.execute(
                        """
                        INSERT INTO agent_decisions (
                            id, ticket_id, seq, stage, outcome, reason, metadata_json,
                            latency_ms, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"dec_{uuid.uuid4().hex[:12]}",
                            ticket.id,
                            idx,
                            decision.stage,
                            decision.outcome,
                            decision.reason,
                            json.dumps(decision.metadata),
                            decision.latency_ms,
                            decision.created_at,
                        ),
                    )
                if escalation is not None:
                    self._sqlite_conn.execute(
                        """
                        INSERT INTO escalations (
                            id, ticket_id, status, reason, urgency, category, handoff_summary,
                            approval_action_id, resolved_by, resolution_note,
                            created_at, resolved_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            escalation.id,
                            escalation.ticket_id,
                            escalation.status,
                            escalation.reason,
                            escalation.urgency,
                            escalation.category,
                            escalation.handoff_summary,
                            escalation.approval_action_id,
                            escalation.resolved_by,
                            escalation.resolution_note,
                            escalation.created_at,
                            escalation.resolved_at,
                        ),
                    )
                self._sqlite_conn.commit()
            except Exception:
                self._sqlite_conn.rollback()
                raise

    def _row_to_ticket(self, row: Any, decisions: list[DecisionEntry]) -> TicketRecord:
        return TicketRecord(
            id=row["id"],
            customer_id=row["customer_id"],
            subject=row["subject"],
            message=row["message"],
            language=row["language"],
            profile=row["profile"],
            provider_mode=row["provider_mode"],
            status=row["status"],
            category=row["category"],
            urgency=row["urgency"],
            answer_text=row["answer_text"],
            citations=json.loads(row["citations_json"]),
            grounding_score=float(row["grounding_score"]),
            total_latency_ms=float(row["total_latency_ms"]),
            estimated_cost_usd=float(row["estimated_cost_usd"]),
            escalation_id=row["escalation_id"],
            decisions=decisions,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_escalation(self, row: Any) -> EscalationRecord:
        return EscalationRecord(
            id=row["id"],
            ticket_id=row["ticket_id"],
            status=row["status"],
            reason=row["reason"],
            urgency=row["urgency"],
            category=row["category"],
            handoff_summary=row["handoff_summary"],
            approval_action_id=row["approval_action_id"],
            resolved_by=row["resolved_by"],
            resolution_note=row["resolution_note"],
            created_at=row["created_at"],
            resolved_at=row["resolved_at"],
        )

    def get_ticket(self, ticket_id: str) -> TicketRecord | None:
        if self.is_postgres:
            with self._pg_conn() as conn:
                row = conn.execute("SELECT * FROM tickets WHERE id = %s", (ticket_id,)).fetchone()
                if row is None:
                    return None
                dec_rows = conn.execute(
                    "SELECT * FROM agent_decisions WHERE ticket_id = %s ORDER BY seq ASC",
                    (ticket_id,),
                ).fetchall()
        else:
            assert self._sqlite_conn is not None
            with self._lock:
                row = self._sqlite_conn.execute(
                    "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
                ).fetchone()
                if row is None:
                    return None
                dec_rows = self._sqlite_conn.execute(
                    "SELECT * FROM agent_decisions WHERE ticket_id = ? ORDER BY seq ASC",
                    (ticket_id,),
                ).fetchall()
        decisions = [
            DecisionEntry(
                stage=d["stage"],
                outcome=d["outcome"],
                reason=d["reason"],
                metadata=json.loads(d["metadata_json"]),
                latency_ms=float(d["latency_ms"]),
                created_at=d["created_at"],
            )
            for d in dec_rows
        ]
        return self._row_to_ticket(row, decisions)

    def list_tickets(self, limit: int = 50) -> list[TicketRecord]:
        if self.is_postgres:
            with self._pg_conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM tickets ORDER BY created_at DESC LIMIT %s", (limit,)
                ).fetchall()
                results: list[TicketRecord] = []
                for row in rows:
                    dec_rows = conn.execute(
                        "SELECT * FROM agent_decisions WHERE ticket_id = %s ORDER BY seq ASC",
                        (row["id"],),
                    ).fetchall()
                    decisions = [
                        DecisionEntry(
                            stage=d["stage"],
                            outcome=d["outcome"],
                            reason=d["reason"],
                            metadata=json.loads(d["metadata_json"]),
                            latency_ms=float(d["latency_ms"]),
                            created_at=d["created_at"],
                        )
                        for d in dec_rows
                    ]
                    results.append(self._row_to_ticket(row, decisions))
                return results
        assert self._sqlite_conn is not None
        with self._lock:
            rows = self._sqlite_conn.execute(
                "SELECT * FROM tickets ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            results = []
            for row in rows:
                dec_rows = self._sqlite_conn.execute(
                    "SELECT * FROM agent_decisions WHERE ticket_id = ? ORDER BY seq ASC",
                    (row["id"],),
                ).fetchall()
                decisions = [
                    DecisionEntry(
                        stage=d["stage"],
                        outcome=d["outcome"],
                        reason=d["reason"],
                        metadata=json.loads(d["metadata_json"]),
                        latency_ms=float(d["latency_ms"]),
                        created_at=d["created_at"],
                    )
                    for d in dec_rows
                ]
                results.append(self._row_to_ticket(row, decisions))
            return results

    def list_escalations(
        self, status: str | None = None, limit: int = 100
    ) -> list[EscalationRecord]:
        if self.is_postgres:
            with self._pg_conn() as conn:
                if status:
                    rows = conn.execute(
                        "SELECT * FROM escalations WHERE status = %s "
                        "ORDER BY created_at DESC LIMIT %s",
                        (status, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM escalations ORDER BY created_at DESC LIMIT %s", (limit,)
                    ).fetchall()
        else:
            assert self._sqlite_conn is not None
            with self._lock:
                if status:
                    rows = self._sqlite_conn.execute(
                        "SELECT * FROM escalations WHERE status = ? "
                        "ORDER BY created_at DESC LIMIT ?",
                        (status, limit),
                    ).fetchall()
                else:
                    rows = self._sqlite_conn.execute(
                        "SELECT * FROM escalations ORDER BY created_at DESC LIMIT ?", (limit,)
                    ).fetchall()
        return [self._row_to_escalation(r) for r in rows]

    def resolve_escalation(
        self,
        escalation_id: str,
        resolved_by: str,
        resolution_note: str,
        status: str = "resolved",
    ) -> EscalationRecord | None:
        """Atomically transition pending_human -> resolved/dismissed; raises on replay."""
        now = utc_now_iso()
        if self.is_postgres:
            with self._pg_conn() as conn, conn.transaction():
                updated = conn.execute(
                    """
                    UPDATE escalations
                    SET status = %s, resolved_by = %s, resolution_note = %s, resolved_at = %s
                    WHERE id = %s AND status = 'pending_human'
                    RETURNING *
                    """,
                    (status, resolved_by, resolution_note, now, escalation_id),
                ).fetchone()
                if updated is None:
                    exists = conn.execute(
                        "SELECT id FROM escalations WHERE id = %s", (escalation_id,)
                    ).fetchone()
                    if exists is None:
                        return None
                    raise EscalationConflictError(
                        f"Escalation {escalation_id} is no longer pending_human"
                    )
                conn.execute(
                    "UPDATE tickets SET status = 'human_resolved', answer_text = %s, "
                    "updated_at = %s WHERE id = %s",
                    (resolution_note, now, updated["ticket_id"]),
                )
                seq_row = conn.execute(
                    "SELECT COALESCE(MAX(seq), -1) AS max_seq "
                    "FROM agent_decisions WHERE ticket_id = %s",
                    (updated["ticket_id"],),
                ).fetchone()
                next_seq = int(seq_row["max_seq"]) + 1 if seq_row else 0
                conn.execute(
                    """
                    INSERT INTO agent_decisions (
                        id, ticket_id, seq, stage, outcome, reason, metadata_json,
                        latency_ms, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        f"dec_{uuid.uuid4().hex[:12]}",
                        updated["ticket_id"],
                        next_seq,
                        "human_operator",
                        status,
                        f"Resolved by {resolved_by}",
                        json.dumps({"resolved_by": resolved_by}),
                        0.0,
                        now,
                    ),
                )
                return self._row_to_escalation(updated)

        assert self._sqlite_conn is not None
        with self._lock:
            try:
                cur = self._sqlite_conn.execute(
                    """
                    UPDATE escalations
                    SET status = ?, resolved_by = ?, resolution_note = ?, resolved_at = ?
                    WHERE id = ? AND status = 'pending_human'
                    """,
                    (status, resolved_by, resolution_note, now, escalation_id),
                )
                if cur.rowcount == 0:
                    exists = self._sqlite_conn.execute(
                        "SELECT id FROM escalations WHERE id = ?", (escalation_id,)
                    ).fetchone()
                    if exists is None:
                        return None
                    raise EscalationConflictError(
                        f"Escalation {escalation_id} is no longer pending_human"
                    )
                row = self._sqlite_conn.execute(
                    "SELECT * FROM escalations WHERE id = ?", (escalation_id,)
                ).fetchone()
                self._sqlite_conn.execute(
                    "UPDATE tickets SET status = 'human_resolved', answer_text = ?, "
                    "updated_at = ? WHERE id = ?",
                    (resolution_note, now, row["ticket_id"]),
                )
                seq_row = self._sqlite_conn.execute(
                    "SELECT COALESCE(MAX(seq), -1) AS max_seq "
                    "FROM agent_decisions WHERE ticket_id = ?",
                    (row["ticket_id"],),
                ).fetchone()
                next_seq = int(seq_row["max_seq"]) + 1 if seq_row else 0
                self._sqlite_conn.execute(
                    """
                    INSERT INTO agent_decisions (
                        id, ticket_id, seq, stage, outcome, reason, metadata_json,
                        latency_ms, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"dec_{uuid.uuid4().hex[:12]}",
                        row["ticket_id"],
                        next_seq,
                        "human_operator",
                        status,
                        f"Resolved by {resolved_by}",
                        json.dumps({"resolved_by": resolved_by}),
                        0.0,
                        now,
                    ),
                )
                self._sqlite_conn.commit()
                return self._row_to_escalation(row)
            except Exception:
                self._sqlite_conn.rollback()
                raise

    def save_eval_run(
        self,
        run_date: str,
        profile: str,
        provider_mode: str,
        summary_dict: dict[str, Any],
    ) -> str:
        eval_id = f"eval_{uuid.uuid4().hex[:12]}"
        payload = json.dumps(summary_dict)
        now = utc_now_iso()
        if self.is_postgres:
            with self._pg_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO eval_runs (
                        id, run_date, profile, provider_mode, summary_json, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (eval_id, run_date, profile, provider_mode, payload, now),
                )
                conn.commit()
        else:
            assert self._sqlite_conn is not None
            with self._lock:
                self._sqlite_conn.execute(
                    """
                    INSERT INTO eval_runs (
                        id, run_date, profile, provider_mode, summary_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (eval_id, run_date, profile, provider_mode, payload, now),
                )
                self._sqlite_conn.commit()
        return eval_id

    def counts(self) -> dict[str, int]:
        if self.is_postgres:
            with self._pg_conn() as conn:
                total = conn.execute("SELECT COUNT(*) AS c FROM tickets").fetchone()["c"]
                auto = conn.execute(
                    "SELECT COUNT(*) AS c FROM tickets WHERE status = 'auto_resolved'"
                ).fetchone()["c"]
                esc = conn.execute(
                    "SELECT COUNT(*) AS c FROM escalations WHERE status = 'pending_human'"
                ).fetchone()["c"]
        else:
            assert self._sqlite_conn is not None
            with self._lock:
                total = self._sqlite_conn.execute("SELECT COUNT(*) AS c FROM tickets").fetchone()[
                    "c"
                ]
                auto = self._sqlite_conn.execute(
                    "SELECT COUNT(*) AS c FROM tickets WHERE status = 'auto_resolved'"
                ).fetchone()["c"]
                esc = self._sqlite_conn.execute(
                    "SELECT COUNT(*) AS c FROM escalations WHERE status = 'pending_human'"
                ).fetchone()["c"]
        return {
            "tickets_total": int(total),
            "tickets_auto_resolved": int(auto),
            "escalations_pending": int(esc),
        }
