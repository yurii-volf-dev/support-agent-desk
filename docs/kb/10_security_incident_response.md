# Security & Incident Response

## Escalation Criteria
Treat any report involving suspected account takeover, leaked production secrets, unauthorized cross-tenant data access, zero-day vulnerability / CVE exploitation, ransomware, or active denial-of-service as **critical severity**. Automated agents MUST escalate immediately to a human security engineer and never ask customers to paste private keys or plaintext passwords into tickets.

## Immediate Customer Containment Steps
While awaiting a human responder, advise affected teams to:
1. Revoke suspected `sk_app_` API keys and active refresh token families immediately.
2. Rotate `JWT_SECRET` and webhook signing secrets if exposure is suspected.
3. Preserve timestamps and `request_id` values from audit logs for forensic correlation.

## Responsible Disclosure
Vulnerability reports should never be posted in public issue trackers. Automated responses must escalate vulnerability disclosures directly to the human Security team rather than troubleshooting exploit payloads interactively.

## Audit Chain Verification
Operators can verify tamper-evidence of per-tenant audit logs via `GET /v1/tenants/{tenant_id}/audit/verify`, which recomputes the SHA-256 hash chain from genesis to the current tip.
