# PostgreSQL Connection Pooling

## Recommended Pool Sizing
Default application workers configure `pool_min=2` and `pool_max=10` connections per container replica. Avoid raising `pool_max` blindly across many Kubernetes replicas: total active connections (`replicas * pool_max`) must stay below PostgreSQL's `max_connections` minus a **15% reserve** for migrations, monitoring, and superuser maintenance.

## Statement & Idle Timeouts
Configure `statement_timeout=15000ms` (15 seconds) on API roles to prevent runaway analytical queries from exhausting worker slots. Set `idle_in_transaction_session_timeout=30000ms` so abandoned transactions do not hold row locks indefinitely.

## Lock Contention & SKIP LOCKED
Background queue workers claim jobs using `SELECT ... FOR UPDATE SKIP LOCKED` inside a single short transaction. Never hold database transactions open across outbound HTTP calls (LLM inference, webhook delivery, or payment provider requests); persist state first and dispatch asynchronously.

## Diagnosing Pool Exhaustion
If logs show `PoolTimeout` or `too many clients already`, inspect `pg_stat_activity` grouped by `state` and `application_name`. Introduce PgBouncer in **transaction pooling** mode when scaling beyond 10 replicas, and disable server-side prepared statements if required by older pooler versions.
