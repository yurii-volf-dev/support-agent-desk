# Rate Limits & Quotas

## Sliding-Window Tiers
Rate limits are enforced per `(tenant_id, api_key_id, endpoint_group)` using a 60-second sliding window:
- **Free tier:** `60` requests/minute (`10` concurrent SSE streams max).
- **Pro tier:** `600` requests/minute (`50` concurrent SSE streams max).
- **Enterprise tier:** `3000` requests/minute default, configurable up to `12000` requests/minute via contract override.

## Response Headers
Every API response includes standard rate-limit telemetry headers:
- `X-RateLimit-Limit`: ceiling for the current 60-second window.
- `X-RateLimit-Remaining`: remaining requests permitted before throttling.
- `X-RateLimit-Reset`: Unix epoch timestamp (seconds) when oldest counted calls drop out of the window.

## Handling HTTP 429
When a caller exceeds the ceiling, the gateway returns HTTP `429 Too Many Requests` with error code `RATE_LIMITED` and a `Retry-After` header in integer seconds. Clients should implement exponential backoff with full jitter starting from `Retry-After`, capped at 30 seconds, and avoid tight retry loops.

## Burst Protection
Write endpoints (`POST /v1/ingest`, `POST /v1/orders/reserve`) apply an additional per-IP burst bucket of **20 requests per second** to shield downstream databases from accidental client loops. Burst rejections return `429` with `scope: "burst"`.
