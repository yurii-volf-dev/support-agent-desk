# Enterprise SLA & Platform Limits

## Supported Plan Limits
Default technical platform ceilings across workspace tiers:
- Maximum single Markdown/text document ingestion payload: **512 KB (`524288` bytes)**.
- Maximum MCP HTTP request payload: **64 KB (`65536` bytes)**.
- Maximum `Idempotency-Key` length: **128 characters**, retained for **24 hours**.
- Maximum SSE reconnect replay buffer: **200 events** per tenant.

## Custom Contractual Commitments
Automated support agents MUST NOT quote custom uptime guarantees, SLA credit formulas, custom pricing discounts, dedicated single-tenant VPC pricing, or legally binding response-time penalties. Questions asking for bespoke SLAs, SOC 2 / ISO 27001 attestation letters, or signed procurement questionnaires must be escalated to a human account specialist.

## Supported Runtime Versions
Official containers target **Python 3.12+**, **Node.js 24 LTS (ESM)**, and **PostgreSQL 16+**. Older end-of-life runtimes are not covered by compatibility fixes.
