# ADR-0005: Postgres-backed job queue (Procrastinate) instead of Celery

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
A questionnaire run fans out 300+ long LLM jobs. These must survive pod restarts, avoid duplicate execution, and integrate with async LangGraph.

## Decision
Use **Procrastinate** (Postgres, asyncio-native). Its properties:
- **Transactional enqueue:** jobs are enqueued in the same transaction as the business write, so no outbox is needed.
- **`queueing_lock`:** one queued job per question.
- **Crash recovery:** retries, plus worker heartbeats with stalled-job retry.
- **Periodic tasks:** cover the watchdog, stale-answer scans and purges.
- **Scaling:** KEDA's `postgresql` scaler works on queue depth.

Redis is kept only for cache, rate limits and SSE streams. It is non-critical: losing it loses no work.

## Consequences
- Queue load lands on Postgres. This is acceptable at our volumes (SKIP LOCKED + LISTEN/NOTIFY) and must be monitored.
- Fan-in uses a Postgres completion counter, not chords.

## Alternatives considered
- **Celery + Redis:**
  - Visibility-timeout redelivery can run long tasks twice, and a dead pod can stall its work for hours.
  - Fork + asyncio pitfalls.
  - Fragile chords.
- **Temporal / Hatchet:** extra stateful clusters to operate.
- **Dramatiq / Taskiq:** only marginally better than Celery here.
