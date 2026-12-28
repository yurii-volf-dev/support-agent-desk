# RBAC & Scoped API Keys

## Role Matrix
Every tenant workspace enforces four fixed roles:
- `owner`: full access including billing settings, role reassignment, API key revocation, and workspace deletion.
- `admin`: manage projects, members (except `owner`), scoped API keys, and read audit logs.
- `member`: create and update projects and read operational dashboards.
- `viewer`: strictly read-only access to projects and analytics.

## Last-Owner Protection
A tenant must always maintain at least one active `owner`. Attempts to demote or remove the last remaining owner fail deterministically with HTTP `409 LAST_OWNER_PROTECTED`.

## Scoped API Keys
Service-to-service API keys use the prefix `sk_app_` and are stored exclusively as SHA-256 digests (`key_hash`). Full plaintext keys are displayed **once** at creation time and cannot be retrieved again. Key creation enforces non-escalation: callers cannot grant scopes outside their own role permissions (`403 SCOPE_ESCALATION_DENIED`).

## Rotating Compromised Keys
Create a replacement key with the same scopes, roll the new key to your runtime secret manager, verify traffic switches over in the audit log, and immediately call `DELETE /v1/tenants/{tenant_id}/api-keys/{key_id}`. Revocation takes effect immediately across all replicas.
