# Error Codes & Troubleshooting

## Standard JSON Error Envelope
All API errors return a machine-readable JSON object containing `code`, `message`, `request_id`, and optional `details`. Always include `request_id` when opening a support ticket so operators can correlate logs without pasting credentials.

## Common HTTP Status Codes
- `400 BAD_REQUEST`: malformed JSON, missing required field, or unsupported enum value.
- `401 UNAUTHORIZED`: missing/invalid Bearer token, expired JWT, or invalid `X-Operator-Key`.
- `403 FORBIDDEN`: valid identity lacks required role, scope, tenant match (`TENANT_ISOLATION_VIOLATION`), or allowed `Origin`.
- `404 NOT_FOUND`: unknown resource ID or expired MCP session (`SESSION_NOT_FOUND`).
- `409 CONFLICT`: idempotency payload mismatch (`IDEMPOTENCY_CONFLICT`), already-resolved escalation (`ALREADY_RESOLVED`), or last-owner demotion.
- `413 PAYLOAD_TOO_LARGE`: request body exceeds the 64 KB MCP gateway ceiling or 512 KB ingestion ceiling.
- `429 RATE_LIMITED`: sliding-window or burst cap hit; honor `Retry-After`.
- `503 SERVICE_UNAVAILABLE`: `/readyz` failing due to PostgreSQL connectivity or startup warmup.

## Troubleshooting Cross-Tenant 403 Errors
Confirm the `tid` claim inside your decoded JWT payload matches the `:tenant_id` URL path segment. Admin keys are strictly tenant-bound and cannot enumerate other tenants.
