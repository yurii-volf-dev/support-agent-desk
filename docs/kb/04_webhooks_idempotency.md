# Webhooks & Idempotency

## Signature Verification Header
All outbound settlement webhooks carry `X-Webhook-Signature: t=<unix_seconds>,v1=<hex_hmac_sha256>`. The HMAC-SHA256 digest is computed over the exact signed payload string `<unix_seconds>.<raw_request_body>` using your endpoint's shared webhook signing secret. Verify using a constant-time comparison (`hmac.compare_digest` in Python or `crypto.timingSafeEqual` in Node.js) on the **raw unparsed body bytes**.

## Replay Window
Receivers must reject webhook events whose timestamp `t` differs from server UTC time by more than **300 seconds (5 minutes)**. Events outside the tolerance window indicate stale replays or receiver clock drift.

## Retry Schedule & Dead-Letter Queue
If your endpoint does not respond with `2xx` within **5 seconds**, delivery retries automatically using exponential backoff across **6 attempts**: `10s`, `60s`, `5m`, `30m`, `2h`, and `6h`. After the 6th failed attempt, the event moves to the **Dead-Letter Queue (DLQ)** where operators can inspect and replay it for up to **14 days**.

## Idempotency Keys
Mutating endpoints such as `POST /v1/orders/reserve` accept an `Idempotency-Key` header (recommended UUIDv4, max 128 characters). Retrying the same key with an identical request body returns HTTP `200` with `replayed: true` and the original receipt. Reusing an existing key with a **different** request payload returns HTTP `409 IDEMPOTENCY_CONFLICT`. Keys remain locked for **24 hours**.
