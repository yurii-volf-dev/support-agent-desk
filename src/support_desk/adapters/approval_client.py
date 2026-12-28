"""HTTP adapter targeting ai-human-approval-engine (POST /api/actions)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class ApprovalClient:
    """Submits human-escalation handoffs to ai-human-approval-engine when configured."""

    def __init__(
        self,
        base_url: str = "",
        agent_token: str = "",
        timeout_seconds: float = 8.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.agent_token = agent_token
        self._client = client or (httpx.Client(timeout=timeout_seconds) if self.base_url else None)

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.agent_token)

    def submit_escalation_action(
        self,
        ticket_id: str,
        category: str,
        title: str,
        rationale: str,
        payload: dict[str, Any],
        amount_usd: float | None = None,
    ) -> str | None:
        if not self.enabled or self._client is None:
            return None
        action_category = "spending" if category == "billing" else "external_send"
        body: dict[str, Any] = {
            "agentId": "support-agent-desk",
            "category": action_category,
            "title": title[:200],
            "rationale": rationale[:1000],
            "payload": {"ticketId": ticket_id, **payload},
        }
        if amount_usd is not None:
            body["amountUsd"] = amount_usd
        headers = {
            "Authorization": f"Bearer {self.agent_token}",
            "Content-Type": "application/json",
        }
        try:
            resp = self._client.post(f"{self.base_url}/api/actions", json=body, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            action = data.get("action", {})
            action_id = action.get("id")
            return str(action_id) if action_id else None
        except Exception as exc:
            logger.warning("Approval engine submission failed for ticket %s: %s", ticket_id, exc)
            return None
