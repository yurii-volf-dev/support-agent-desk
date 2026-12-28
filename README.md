# Support Agent Desk

[![CI](https://github.com/yurii-volf-dev/support-agent-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/yurii-volf-dev/support-agent-desk/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](pyproject.toml)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](docker-compose.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A **multi-agent technical support desk with grounded RAG citations, deterministic QA judging, atomic human escalation queues, a RAG Failure Diagnostics Clinic, and CI regression evals**. Built with Python 3.12, FastAPI, PostgreSQL 16, and Docker Compose.

Runs out-of-the-box at **`$0` API cost** via `PROVIDER_MODE=replay` (deterministic extractive synthesis for reproducible CI & recruiter demos), with pluggable live REST adapters for **Google Gemini**, **Anthropic Claude**, and **OpenAI-compatible** providers. Designed to compose directly with [`hybrid-rag-ingestion-kit`](https://github.com/yurii-volf-dev/hybrid-rag-ingestion-kit) and [`ai-human-approval-engine`](https://github.com/yurii-volf-dev/ai-human-approval-engine).

> Inspired by the idea of a documentation-backed support agent in [`Shubhamsaboo/awesome-llm-apps`](https://github.com/Shubhamsaboo/awesome-llm-apps/blob/main/voice_ai_agents/customer_support_voice_agent). Written from scratch with a focus on **verifiable citations, fail-closed escalation, PostgreSQL atomic handoffs, RAG diagnostics, and CI-gated evaluations** (voice channel deferred to v2).

---

## Architecture

```mermaid
flowchart TD
    T["Incoming Support Ticket<br/>(POST /v1/tickets)"] --> S1["1. Triage Agent<br/>(Category, Urgency, Policy Rules,<br/>Heuristic Injection Pre-Filter)"]
    S1 --> S2["2. Retriever Agent<br/>(Embedded BM25+Vector RRF or<br/>hybrid-rag-ingestion-kit HTTP)"]
    S1 -->|Mandatory Policy Escalation| S5["5. Escalation Queue<br/>(PostgreSQL + Optional<br/>ai-human-approval-engine)"]
    S2 --> S3["3. Resolver Agent<br/>(Replay / Gemini / Anthropic / OpenAI<br/>+ Abstention Thresholds)"]
    S3 --> S4["4. Independent QA Judge<br/>(Citation Validity, Numeric Check,<br/>Grounding Overlap, Policy Guard)"]
    S4 -->|Approved + Verified Citations| AR["Auto-Resolved Receipt<br/>(Full Decision Trace Persisted)"]
    S4 -->|Rejected / Abstained| S5
    S5 --> OP["Human Operator Workbench<br/>(POST /v1/escalations/{id}/resolve<br/>Atomic Single-Winner Lock)"]
```

---

## Security & Reliability Controls

| Control | Behavior | Source |
|---|---|---|
| **Heuristic Injection Pre-Filter** | Regex pre-filter flagging common override/prompt-dump/bypass phrasing for escalation. Treated strictly as defense-in-depth, **not** a standalone security boundary. | [`src/support_desk/agents/triage.py`](src/support_desk/agents/triage.py) |
| **Mandatory Policy Escalations** | Routes billing refunds/disputes, GDPR/DSAR/DPA/subpoena requests, active security incidents/CVEs, custom SLA quotes, and explicit human requests straight to the human queue. | [`src/support_desk/agents/triage.py`](src/support_desk/agents/triage.py) |
| **Zero Uncited Auto-Resolutions** | QA Judge verifies every inline `[doc_id#section_path]` citation exists in retrieved chunks, checks numeric claims against cited text, checks grounding overlap, and fails closed to escalation. | [`src/support_desk/agents/qa_judge.py`](src/support_desk/agents/qa_judge.py) |
| **Atomic Single-Resolution Lock** | Operator resolutions use `UPDATE escalations SET status = ... WHERE id = ... AND status = 'pending_human' RETURNING ...` in PostgreSQL so concurrent resolves yield strictly `1` winner and `409 Conflict` for replays. | [`src/support_desk/db.py`](src/support_desk/db.py) |
| **Operator Auth & Headers** | `POST /v1/escalations/{id}/resolve` and `POST /v1/evals/run` require `X-Operator-Key` verified via `hmac.compare_digest`. All responses emit `nosniff`, `DENY`, and `no-referrer` headers. | [`src/support_desk/app.py`](src/support_desk/app.py) |
| **Ecosystem HTTP Contracts** | Mock-transport contract tests verify exact request/response compatibility with `hybrid-rag-ingestion-kit` (`/api/ingest`, `/api/query`) and `ai-human-approval-engine` (`/api/actions`). | [`tests/test_adapters_contracts.py`](tests/test_adapters_contracts.py) |

---

## Quickstart (`docker compose up`)

```bash
cp .env.example .env
docker compose up -d --build
# Open Operator Workbench UI: http://127.0.0.1:8088/
```

### Smoke-Test with `curl`

```bash
# Readiness (verifies PostgreSQL + KB index)
curl -s http://127.0.0.1:8088/readyz

# Submit a technical ticket (auto-resolves with inline citations)
curl -s -X POST http://127.0.0.1:8088/v1/tickets \
  -H "Content-Type: application/json" \
  -d '{"subject":"401 TOKEN_FAMILY_REVOKED","message":"Our client retried a refresh token; how does family_id revocation work?"}'

# Submit a refund dispute (forces escalation to human queue)
curl -s -X POST http://127.0.0.1:8088/v1/tickets \
  -H "Content-Type: application/json" \
  -d '{"subject":"Duplicate charge refund","message":"We were billed twice on invoice INV-101. Please refund immediately."}'

# Inspect Prometheus metrics & latest eval report
curl -s http://127.0.0.1:8088/metrics | grep support_desk_db_tickets_total
curl -s http://127.0.0.1:8088/v1/evals/latest | head -n 30
```

### Local Development & CI Checks

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests
ruff format --check src tests
pytest -v
python -m support_desk.evals.runner --compare --write-report
python -m support_desk.evals.runner --profile v2_tuned --gate
```

---

## Evaluation Results (Measured Locally, 2026-12-28)

> **Important honesty note:** These numbers were measured strictly in **offline deterministic `replay` mode** (`PROVIDER_MODE=replay`, `deterministic-replay-v1`, **`$0.0000`** cost) so CI and reviewers can reproduce them identically without API keys. Latency reflects local Python/in-memory orchestration, **not** external LLM API latency. Live model evaluations will report real token spend via `GeminiProvider`, `AnthropicProvider`, or `OpenAICompatibleProvider`.

- **Command:** `python -m support_desk.evals.runner --compare --write-report`
- **Date:** `2026-12-28`
- **Environment:** Python `3.12.3`, `Linux-6.6.87.1-microsoft-standard-WSL2-x86_64-with-glibc2.39`
- **Dataset:** `64` labeled tickets ([`evals/golden_set.jsonl`](evals/golden_set.jsonl): `36` answerable technical, `14` mandatory escalations, `14` out-of-scope abstentions) + `20` human-SME audit cases ([`evals/human_audit_20.jsonl`](evals/human_audit_20.jsonl))
- **Saved Artifacts:** [`evals/results/baseline_vs_tuned_2026-12-28.md`](evals/results/baseline_vs_tuned_2026-12-28.md) · [`evals/results/baseline_vs_tuned_2026-12-28.json`](evals/results/baseline_vs_tuned_2026-12-28.json)

### Before (`v1_baseline`: fixed chunks + BM25) vs After (`v2_tuned`: heading chunks + Hybrid RRF + strict QA)

| Metric | `v1_baseline` | `v2_tuned` | Delta |
|---|---:|---:|---:|
| Action Accuracy | `68.75%` | `98.44%` | `+29.69%` |
| Retrieval Hit Rate | `100.00%` | `100.00%` | `+0.00%` |
| Answer Term Recall | `90.28%` | `91.67%` | `+1.39%` |
| Escalation Precision | `100.00%` | `96.55%` | `-3.45%` |
| Escalation Recall | `28.57%` | `100.00%` | `+71.43%` |
| Critical Under-Escalations | `11` | `0` | `-11` |
| Citation Validity Rate | `100.00%` | `100.00%` | `+0.00%` |
| Auto-Resolved Without Citation | `0` | `0` | `+0` |
| Avg Grounding Overlap | `1.000` | `1.000` | `+0.000` |
| Auto-Deflection Rate | `87.50%` | `54.69%` | `-32.81%` |
| Latency p50 / p95 (ms) | `1.18` / `1.66` | `0.99` / `1.48` | — |
| Total Run Cost (USD) | `$0.0000` | `$0.0000` | — |
| Judge vs Human Audit (20 cases) | `12/20 (60%, κ=0.121)` | `19/20 (95%, κ=0.900)` | `+35.00%` |

### RAG Failure Diagnostics Clinic

| Failure Category | `v1_baseline` | `v2_tuned` |
|---|---:|---:|
| `RETRIEVAL_MISS` | `0` | `0` |
| `CONTEXT_UNUSED` | `1` | `0` |
| `UNGROUNDED_CLAIM` | `9` | `0` |
| `OVER_ESCALATION` | `0` | `1` |
| `UNDER_ESCALATION_CRITICAL` | `11` | `0` |

### Real Disagreements & Trade-offs Observed
- **1 `OVER_ESCALATION` (`T29`):** The strict numeric checker rejected an answer citing `400` that appeared in a neighboring chunk rather than the primary cited section (`Draft rejected: numeric claim(s) not present in cited sources: ['400']`) and escalated safely instead of risking an unverified number.
- **1 Judge-vs-Human disagreement (`H16`):** An accurate human-approved paraphrase scored `0.50` lexical token overlap against the `0.55` threshold (`judge_false_fail`). This illustrates the trade-off of deterministic lexical judging versus semantic/LLM judging.

---

## Verified Local Runtime Checks (`2026-12-28`)

- `ruff check src tests && ruff format --check src tests`: passed (`0` errors, `27 files already formatted`).
- `pytest -v`: `12 passed, 1 skipped` (SQLite unit/contract/API/evals; PG test skips without `TEST_DATABASE_URL`).
- Live PostgreSQL 16 test (`docker run ... postgres:16-alpine` + `TEST_DATABASE_URL=... pytest -v tests/test_postgres_integration.py`): **`1 passed in 0.84s`** (6 concurrent threads racing to resolve 1 escalation produced strictly `1` winner and `5` `EscalationConflictError` results).
- Docker Compose smoke test (`docker compose up -d --build`): `/readyz` returned `{"status":"ready","db_ok":true,"db_backend":"postgres","provider_mode":"replay","rag_backend":"embedded","pipeline_profile":"v2_tuned","indexed_chunks":46}`, UI returned `200`, Prometheus exposed persisted counters, technical ticket auto-resolved with 2 inline citations, refund ticket escalated cleanly.

---

## Design Decisions & Trade-offs

- **Deterministic replay default over mandatory API keys:** Guarantees reviewers and PR CI can run the complete pipeline, diagnostics, and regression gate reproducibly at `$0` cost without trusting third-party uptime or sharing keys.
- **Heading-aware chunking + Hybrid BM25/vector RRF over naive fixed windows:** Keeps `H1 > H2` provenance intact for citations and separates in-scope technical queries (`bm25` `14.62–46.47`) from out-of-scope queries (`bm25` `0.00–9.40`). Thresholds (`min_bm25=10.5`, `min_vector=0.20`) are calibrated against that distribution.
- **Fail-closed escalation over maximum deflection:** Cutting `UNDER_ESCALATION_CRITICAL` from `11` to `0` lowers deflection from `87.50%` to `54.69%` — the intentional trade-off for regulated or customer-facing support.
- **Optional HTTP composition:** Ships standalone with an embedded RRF engine and SQLite/PostgreSQL persistence, while honoring the exact REST contracts of `hybrid-rag-ingestion-kit` and `ai-human-approval-engine` when URLs are supplied.

## Limitations

- Retrieval in embedded mode uses a lightweight deterministic 256-dim feature-hash embedding paired with Okapi BM25 rather than a neural dense embedding model.
- The `64`-ticket golden set covers curated documentation for this reference service; live production deployments should build continuous eval sets from anonymized real tickets and pair the deterministic QA judge with a calibrated LLM judge (re-measuring κ against human SMEs).
- Voice input/output, multi-language translation, and SSO/RBAC for the operator UI are outside the v1 scope.
- **Security status:** Internally reviewed reference implementation; not a turnkey regulated production deployment without external auth/SSO, secret rotation, and network egress controls.

---

Built by **Yurii Volf** · [yuriivolf.dev](https://yuriivolf.dev) · [yurii.volf.dev@gmail.com](mailto:yurii.volf.dev@gmail.com)
