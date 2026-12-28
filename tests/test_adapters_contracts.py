"""Contract tests for RemoteRagClient and ApprovalClient using httpx.MockTransport."""

import json

import httpx

from support_desk.adapters.approval_client import ApprovalClient
from support_desk.adapters.rag_client import RemoteRagClient
from support_desk.kb.loader import KbDocument


def test_remote_rag_client_matches_hybrid_rag_kit_contract() -> None:
    captured: list[tuple[str, str, dict[str, object], dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append((request.method, request.url.path, body, dict(request.headers)))
        if request.url.path == "/api/ingest":
            return httpx.Response(201, json={"status": "created"})
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "docId": "04_webhooks_idempotency",
                        "title": "Webhooks & Idempotency",
                        "sectionPath": "Webhooks > Replay Window",
                        "chunkHash": "abc123",
                        "chunkIndex": 1,
                        "rrfScore": 0.032,
                        "bm25Score": 4.2,
                        "vectorScore": 0.65,
                        "snippet": "Replay tolerance is 300 seconds.",
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    rag = RemoteRagClient(base_url="http://rag-kit:3335", api_key="rag-secret", client=client)

    assert (
        rag.index_documents(
            [
                KbDocument(
                    doc_id="04_webhooks_idempotency",
                    title="Webhooks",
                    content="# Webhooks",
                    source_path="docs/kb/04_webhooks_idempotency.md",
                )
            ]
        )
        == 1
    )
    hits = rag.query("replay window", mode="hybrid", top_k=3)
    assert len(hits) == 1
    assert hits[0].citation == "[04_webhooks_idempotency#Webhooks > Replay Window]"

    ingest_method, ingest_path, ingest_body, ingest_headers = captured[0]
    assert (ingest_method, ingest_path) == ("POST", "/api/ingest")
    assert ingest_headers["x-api-key"] == "rag-secret"
    assert ingest_body["contentType"] == "markdown"
    assert ingest_body["docId"] == "04_webhooks_idempotency"

    query_method, query_path, query_body, _ = captured[1]
    assert (query_method, query_path) == ("POST", "/api/query")
    assert query_body["mode"] == "hybrid"
    assert query_body["topK"] == 3


def test_approval_client_matches_approval_engine_contract() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["auth"] = request.headers["authorization"]
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(201, json={"action": {"id": "act_987654"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    approval = ApprovalClient(
        base_url="http://approval:3334",
        agent_token="agent-secret",
        client=client,
    )
    action_id = approval.submit_escalation_action(
        ticket_id="tkt_123",
        category="billing",
        title="Refund escalation",
        rationale="Duplicate charge",
        payload={"urgency": "high"},
    )
    assert action_id == "act_987654"
    assert captured["path"] == "/api/actions"
    assert captured["auth"] == "Bearer agent-secret"
    assert captured["body"]["category"] == "spending"
    assert captured["body"]["agentId"] == "support-agent-desk"
