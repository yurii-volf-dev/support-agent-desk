# Authentication & JWT

## Token Format
Every protected endpoint expects an HTTP header `Authorization: Bearer <access_token>`. Access tokens are signed using **HS256** (RFC 7519) with a 256-bit HMAC secret. The gateway explicitly rejects `alg: none`, `RS256` downgrade attempts, and tokens missing the `tid` (tenant ID) or `exp` claims with HTTP `401 Unauthorized`.

## Token Lifetimes & Refresh Rotation
Access tokens expire after **15 minutes** (`900` seconds). Refresh tokens are opaque 256-bit random strings stored exclusively as SHA-256 hashes and expire after **7 days**. Calling `POST /v1/auth/refresh` consumes the presented refresh token and issues a new pair inside the same session `family_id`.

## Reuse Detection & Revocation
Refresh tokens are strictly single-use. If an already-rotated refresh token is presented a second time, the auth service immediately revokes **every token sharing that `family_id`**, returns HTTP `401` with error code `TOKEN_FAMILY_REVOKED`, and records a high-severity audit log entry.

## Clock Skew & Troubleshooting
The verifier permits up to **30 seconds** of clock skew on `nbf` and `exp`. If valid tokens suddenly return `401 TOKEN_EXPIRED`, verify the client container NTP sync (`timedatectl status`) and confirm the server environment variable `JWT_SECRET` matches the token issuer.
