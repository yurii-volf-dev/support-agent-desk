# MCP Streamable HTTP Transport

## Protocol & Headers
The MCP gateway implements the **Streamable HTTP (`2025-03-26`)** specification on endpoint `POST /mcp`. Requests must include `Content-Type: application/json`, an `Authorization: Bearer <token>` header, and (after initialization) the `Mcp-Session-Id` header issued during the `initialize` handshake.

## Session Lifecycle
Sessions are tracked by server-generated UUIDv4 identifiers and automatically expire after **30 minutes** of inactivity. Clients closing cleanly should send `DELETE /mcp` with the active `Mcp-Session-Id` header to release resources immediately. Missing or expired session IDs return HTTP `404 SESSION_NOT_FOUND`.

## Origin Allowlist & Body Size Limits
To prevent DNS rebinding and memory exhaustion, the gateway validates the `Origin` header against `ALLOWED_ORIGINS` (returning `403 ORIGIN_DENIED` on mismatch) and rejects request bodies larger than **64 KB (`65536` bytes)** with HTTP `413 PAYLOAD_TOO_LARGE`.

## Stdio Transport Alternative
For local IDE integrations (Claude Code, Cursor, VS Code), start the binary with `--transport stdio --profile readonly`. Structured audit logs are routed exclusively to `stderr` so `stdout` carries pure NDJSON JSON-RPC frames without corruption.
