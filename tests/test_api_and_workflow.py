"""End-to-end FastAPI tests covering health, citations, auth, and atomic escalation locks."""

from pathlib import Path

from fastapi.testclient import TestClient

from support_desk.app import create_app
from support_desk.config import Settings


def _make_client(tmp_path: Path) -> TestClient:
    repo_root = Path(__file__).resolve().parents[1]
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'desk.db'}",
        provider_mode="replay",
        operator_api_key="test-op-key",
        kb_dir=str(repo_root / "docs" / "kb"),
        golden_set_path=str(repo_root / "evals" / "golden_set.jsonl"),
        human_audit_path=str(repo_root / "evals" / "human_audit_20.jsonl"),
        eval_results_dir=str(tmp_path / "results"),
    )
    return TestClient(create_app(settings))


def test_health_ready_metrics_and_security_headers(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        r_health = client.get("/healthz")
        assert r_health.status_code == 200
        assert r_health.headers["x-content-type-options"] == "nosniff"
        assert r_health.headers["x-frame-options"] == "DENY"

        r_ready = client.get("/readyz")
        assert r_ready.status_code == 200
        assert r_ready.json()["provider_mode"] == "replay"
        assert r_ready.json()["indexed_chunks"] > 12

        r_metrics = client.get("/metrics")
        assert r_metrics.status_code == 200
        assert "support_desk_db_tickets_total" in r_metrics.text


def test_technical_ticket_auto_resolves_with_verified_citations(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        resp = client.post(
            "/v1/tickets",
            json={
                "subject": "401 TOKEN_FAMILY_REVOKED",
                "message": "Our client reused a refresh token. How does family_id revocation work?",
            },
        )
        assert resp.status_code == 201
        ticket = resp.json()
        assert ticket["status"] == "auto_resolved"
        assert ticket["citations"]
        assert all("#" in c for c in ticket["citations"])
        assert ticket["grounding_score"] >= 0.55

        fetched = client.get(f"/v1/tickets/{ticket['id']}")
        assert fetched.status_code == 200
        assert len(fetched.json()["decisions"]) == 4


def test_escalation_requires_operator_key_and_prevents_double_resolve(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        resp = client.post(
            "/v1/tickets",
            json={
                "subject": "Duplicate invoice charge",
                "message": "We were billed twice and want a refund immediately.",
            },
        )
        assert resp.status_code == 201
        ticket = resp.json()
        assert ticket["status"] == "escalated"
        esc_id = ticket["escalation_id"]
        assert esc_id is not None

        # Unauthorized resolve rejected
        r_unauth = client.post(
            f"/v1/escalations/{esc_id}/resolve",
            json={
                "resolved_by": "ops",
                "resolution_note": "Checked invoice and contacted billing.",
            },
        )
        assert r_unauth.status_code == 401

        # First valid resolve succeeds
        r_ok = client.post(
            f"/v1/escalations/{esc_id}/resolve",
            headers={"X-Operator-Key": "test-op-key"},
            json={
                "resolved_by": "ops_lead",
                "resolution_note": "Verified duplicate and queued reversal.",
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "resolved"

        # Second resolve returns 409 Conflict
        r_dup = client.post(
            f"/v1/escalations/{esc_id}/resolve",
            headers={"X-Operator-Key": "test-op-key"},
            json={"resolved_by": "ops_two", "resolution_note": "Attempting duplicate resolution."},
        )
        assert r_dup.status_code == 409

        # Ticket status reflects human resolution
        t_after = client.get(f"/v1/tickets/{ticket['id']}").json()
        assert t_after["status"] == "human_resolved"
