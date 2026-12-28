# GDPR & Data Deletion

## Privacy Requests Requiring Human Review
All Data Subject Access Requests (DSAR), GDPR Article 17 ("right to erasure") requests, CCPA deletion demands, Data Processing Agreement (DPA) signatures, subpoena/law-enforcement notices, and legal compliance inquiries MUST be routed immediately to a human privacy/legal specialist. Automated agents cannot confirm statutory deadlines, sign legal addenda, or execute bulk personal-data erasure.

## What Customers Should Prepare
Include the workspace `tenant_id`, verified owner email address, and request type (export, correction, or deletion). Identity ownership is verified out-of-band by a human specialist before any irreversible deletion executes.

## Secret & Log Retention Defaults
Standard operational audit logs retain structural metadata (`request_id`, action type, status, SHA-256 entry hash) for compliance integrity. Four classes of credentials (API keys, PATs, AWS access keys, and Bearer tokens) are redacted before indexing in RAG pipelines; dedicated DLP tooling is recommended if storing regulated PII in ticket bodies.
