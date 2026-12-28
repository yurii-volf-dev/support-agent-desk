"""FastAPI service exposing ticket triage, escalation queue, evals, metrics, and operator UI."""

from __future__ import annotations

import hmac
import json
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from support_desk.adapters.approval_client import ApprovalClient
from support_desk.adapters.llm_provider import build_provider
from support_desk.adapters.rag_client import EmbeddedRagClient, RagClient, RemoteRagClient
from support_desk.agents.orchestrator import SupportOrchestrator
from support_desk.config import Settings
from support_desk.db import EscalationConflictError, SupportRepository
from support_desk.evals.runner import build_comparison_report, render_markdown_report
from support_desk.kb.loader import load_kb_documents
from support_desk.models import (
    EscalationRecord,
    EscalationResolveRequest,
    TicketRecord,
    TicketRequest,
)


class MetricsRegistry:
    """Thread-safe in-process Prometheus text metrics collector."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.http_requests: Counter[tuple[str, str, int]] = Counter()
        self.ticket_outcomes: Counter[tuple[str, str]] = Counter()
        self.latencies_ms: list[float] = []

    def observe_http(self, method: str, path: str, status_code: int) -> None:
        with self._lock:
            self.http_requests[(method, path, status_code)] += 1

    def observe_ticket(self, profile: str, status: str, latency_ms: float) -> None:
        with self._lock:
            self.ticket_outcomes[(profile, status)] += 1
            self.latencies_ms.append(latency_ms)
            if len(self.latencies_ms) > 2000:
                self.latencies_ms = self.latencies_ms[-2000:]

    def render_prometheus(self, db_counts: dict[str, int]) -> str:
        lines = [
            "# HELP support_desk_http_requests_total Total HTTP requests handled.",
            "# TYPE support_desk_http_requests_total counter",
        ]
        with self._lock:
            for (method, path, code), val in sorted(self.http_requests.items()):
                lines.append(
                    f'support_desk_http_requests_total{{method="{method}",'
                    f'path="{path}",status="{code}"}} {val}'
                )
            lines.extend(
                [
                    "# HELP support_desk_tickets_processed_total Tickets processed by outcome.",
                    "# TYPE support_desk_tickets_processed_total counter",
                ]
            )
            for (profile, status), val in sorted(self.ticket_outcomes.items()):
                lines.append(
                    f'support_desk_tickets_processed_total{{profile="{profile}",'
                    f'status="{status}"}} {val}'
                )
            buckets = [1.0, 5.0, 25.0, 100.0, 500.0, 2000.0]
            lines.extend(
                [
                    "# HELP support_desk_ticket_latency_ms Ticket pipeline latency histogram (ms).",
                    "# TYPE support_desk_ticket_latency_ms histogram",
                ]
            )
            for b in buckets:
                cnt = sum(1 for v in self.latencies_ms if v <= b)
                lines.append(f'support_desk_ticket_latency_ms_bucket{{le="{b}"}} {cnt}')
            lines.append(
                f'support_desk_ticket_latency_ms_bucket{{le="+Inf"}} {len(self.latencies_ms)}'
            )
            lines.append(f"support_desk_ticket_latency_ms_sum {sum(self.latencies_ms):.3f}")
            lines.append(f"support_desk_ticket_latency_ms_count {len(self.latencies_ms)}")

        lines.extend(
            [
                "# HELP support_desk_db_tickets_total Total tickets persisted in database.",
                "# TYPE support_desk_db_tickets_total gauge",
                f"support_desk_db_tickets_total {db_counts.get('tickets_total', 0)}",
                "# HELP support_desk_escalations_pending Pending human escalations.",
                "# TYPE support_desk_escalations_pending gauge",
                f"support_desk_escalations_pending {db_counts.get('escalations_pending', 0)}",
            ]
        )
        return "\n".join(lines) + "\n"


def _build_rag_client(settings: Settings, docs: list[Any]) -> tuple[RagClient, int]:
    if settings.rag_backend == "remote" and settings.rag_service_url and settings.rag_api_key:
        client: RagClient = RemoteRagClient(
            base_url=settings.rag_service_url,
            api_key=settings.rag_api_key,
        )
        indexed = client.index_documents(docs)
        return client, indexed
    strategy = "fixed_window" if settings.pipeline_profile == "v1_baseline" else "heading_aware"
    client = EmbeddedRagClient(chunk_strategy=strategy)
    indexed = client.index_documents(docs)
    return client, indexed


def _verify_operator_key(presented: str | None, expected: str) -> None:
    if not presented or not hmac.compare_digest(
        presented.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Operator-Key header")


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    metrics = MetricsRegistry()
    static_index = Path(__file__).resolve().parent / "static" / "index.html"

    state: dict[str, Any] = {
        "repo": None,
        "orchestrator": None,
        "indexed_chunks": 0,
        "provider_mode": cfg.provider_mode,
        "ready": False,
    }

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> Iterator[None]:
        repo = SupportRepository(cfg.database_url)
        repo.initialize()
        docs = load_kb_documents(cfg.kb_dir)
        rag_client, indexed = _build_rag_client(cfg, docs)
        provider = build_provider(cfg)
        approval_client = ApprovalClient(
            base_url=cfg.approval_service_url,
            agent_token=cfg.approval_agent_token,
        )
        orchestrator = SupportOrchestrator(
            rag_client=rag_client,
            provider=provider,
            approval_client=approval_client,
            default_profile=cfg.pipeline_profile,
        )
        state["repo"] = repo
        state["orchestrator"] = orchestrator
        state["indexed_chunks"] = indexed
        state["provider_mode"] = provider.mode_name
        state["ready"] = True
        try:
            yield
        finally:
            state["ready"] = False
            repo.close()

    app = FastAPI(
        title="Support Agent Desk",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def security_headers_and_metrics(request: Request, call_next: Any) -> Response:
        start = time.perf_counter()
        response: Response = await call_next(request)
        _ = start
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path != "/metrics":
            metrics.observe_http(request.method, request.url.path, response.status_code)
        return response

    def _repo() -> SupportRepository:
        repo = state["repo"]
        if repo is None:
            raise HTTPException(status_code=503, detail="Database not initialized")
        return repo

    def _orchestrator() -> SupportOrchestrator:
        orch = state["orchestrator"]
        if orch is None:
            raise HTTPException(status_code=503, detail="Orchestrator not initialized")
        return orch

    @app.get("/", include_in_schema=False)
    def serve_ui() -> FileResponse:
        return FileResponse(static_index, media_type="text/html; charset=utf-8")

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "service": "support-agent-desk"}

    @app.get("/readyz")
    def readyz() -> Response:
        repo: SupportRepository | None = state["repo"]
        db_ok = repo.ping() if repo is not None else False
        if not state["ready"] or not db_ok:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "db_ok": db_ok, "ready": state["ready"]},
            )
        return JSONResponse(
            status_code=200,
            content={
                "status": "ready",
                "db_ok": True,
                "db_backend": "postgres" if repo and repo.is_postgres else "sqlite",
                "provider_mode": state["provider_mode"],
                "rag_backend": cfg.rag_backend,
                "pipeline_profile": cfg.pipeline_profile,
                "indexed_chunks": state["indexed_chunks"],
            },
        )

    @app.get("/metrics", response_class=PlainTextResponse)
    def prometheus_metrics() -> str:
        repo: SupportRepository | None = state["repo"]
        counts = repo.counts() if repo is not None and repo.ping() else {}
        return metrics.render_prometheus(counts)

    @app.post("/v1/tickets", response_model=TicketRecord, status_code=201)
    def submit_ticket(req: TicketRequest) -> TicketRecord:
        out = _orchestrator().process_ticket(
            subject=req.subject,
            message=req.message,
            customer_id=req.customer_id,
            language=req.language,
            profile=req.profile,
        )
        _repo().save_ticket_result(out.ticket, out.escalation)
        metrics.observe_ticket(out.ticket.profile, out.ticket.status, out.ticket.total_latency_ms)
        return out.ticket

    @app.get("/v1/tickets", response_model=list[TicketRecord])
    def list_tickets(limit: int = Query(default=50, ge=1, le=200)) -> list[TicketRecord]:
        return _repo().list_tickets(limit=limit)

    @app.get("/v1/tickets/{ticket_id}", response_model=TicketRecord)
    def get_ticket(ticket_id: str) -> TicketRecord:
        ticket = _repo().get_ticket(ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        return ticket

    @app.get("/v1/escalations", response_model=list[EscalationRecord])
    def list_escalations(
        status: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=200),
    ) -> list[EscalationRecord]:
        return _repo().list_escalations(status=status, limit=limit)

    @app.post("/v1/escalations/{escalation_id}/resolve", response_model=EscalationRecord)
    def resolve_escalation(
        escalation_id: str,
        payload: EscalationResolveRequest,
        x_operator_key: str | None = Header(default=None, alias="X-Operator-Key"),
    ) -> EscalationRecord:
        _verify_operator_key(x_operator_key, cfg.operator_api_key)
        try:
            updated = _repo().resolve_escalation(
                escalation_id=escalation_id,
                resolved_by=payload.resolved_by,
                resolution_note=payload.resolution_note,
                status=payload.status,
            )
        except EscalationConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Escalation not found")
        return updated

    @app.get("/v1/evals/latest")
    def latest_eval() -> dict[str, Any]:
        results_dir = Path(cfg.eval_results_dir)
        json_files = sorted(results_dir.glob("baseline_vs_tuned_*.json"), reverse=True)
        if not json_files:
            raise HTTPException(status_code=404, detail="No evaluation report generated yet")
        return json.loads(json_files[0].read_text(encoding="utf-8"))

    @app.post("/v1/evals/run")
    def trigger_eval_run(
        x_operator_key: str | None = Header(default=None, alias="X-Operator-Key"),
    ) -> dict[str, Any]:
        _verify_operator_key(x_operator_key, cfg.operator_api_key)
        report = build_comparison_report(
            cfg,
            command="POST /v1/evals/run",
        )
        out_dir = Path(cfg.eval_results_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"baseline_vs_tuned_{report.run_date}.json").write_text(
            report.model_dump_json(indent=2), encoding="utf-8"
        )
        (out_dir / f"baseline_vs_tuned_{report.run_date}.md").write_text(
            render_markdown_report(report), encoding="utf-8"
        )
        _repo().save_eval_run(
            run_date=report.run_date,
            profile="v2_tuned",
            provider_mode=report.tuned.provider_mode,
            summary_dict=report.tuned.model_dump(exclude={"cases"}),
        )
        return report.model_dump()

    return app


app = create_app()
