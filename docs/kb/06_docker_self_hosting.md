# Docker & Self-Hosting

## Container Security Baseline
Official container images use multi-stage builds running as non-root user `appuser` (UID `>=100`) with zero bundled `.env` files or secrets. Mount secrets at runtime via environment variables, Docker secrets, or your orchestrator's secret store. In production, enable `read_only: true` on the root filesystem and mount `/tmp` as `tmpfs`.

## Health & Readiness Probes
- `GET /healthz`: Liveness probe returning HTTP `200` when the process event loop responds. Does not hit external dependencies.
- `GET /readyz`: Readiness probe returning HTTP `200` only when the database connection succeeds and the KB index is initialized; returns `503` during startup or DB outage.
- `GET /metrics`: Prometheus text exposition endpoint reporting request counts, latency buckets, escalations, and active tickets.

## Port Mapping & Upgrades
The application listens internally on container port `8080`. The default Compose file maps host `${APP_PORT:-8088}` to container `8080` to avoid clashing with services already bound to `8000` or `5432`. Run `docker compose pull && docker compose up -d` for upgrades after backing up PostgreSQL with `pg_dump`.

## Offline Demo Mode
Set `PROVIDER_MODE=replay` to evaluate the full ingestion, retrieval, QA judge, escalation, and operator UI pipeline without external LLM API keys.
