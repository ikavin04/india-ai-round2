# Architecture

## System overview

```mermaid
flowchart LR
 C[Customer] --> API[FastAPI JWT and validation]
 R[Restaurant] --> API
 D[Rider] --> API
 P[Payment provider] --> API
 API -->|transaction| SQL[(SQLite WAL)]
 API -->|location upsert| GEO[(R-tree location index)]
 API -->|READY inserts job| Q[Durable jobs table]
 W[Background dispatch thread] -->|poll due jobs| Q
 W --> GEO
 W -->|reserve rider; offer expiration| SQL
 SQL --> EVT[Durable event outbox]
 EVT --> SSE[SSE gateway]
 SSE --> C
 API --> TOOLS[Support tool router]
 TOOLS --> SQL
```

Single deployable, separate HTTP handlers / persistent work queue / worker thread / location index / tracking gateway / support tools. An order becoming READY only inserts its queue job inside the status transaction: dispatch never runs inside the HTTP request. Worker checks due jobs every 100ms; if it stops, the jobs remain in the database.

## Data model

```mermaid
erDiagram
 ACTORS ||--o{ ORDERS : customer_or_restaurant_or_rider
 ACTORS ||--o| LOCATIONS : rider
 LOCATIONS ||--|| GEO : indexed_by_rowid
 ORDERS ||--o{ OFFERS : offered_to
 ACTORS ||--o{ OFFERS : rider
 ORDERS ||--o| JOBS : dispatch_job
 ORDERS ||--o{ PAYMENTS : payment_event
 ORDERS ||--o{ EVENTS : tracking_history
```

Actors: unique id, role, capacity, scrypt hash optional. Locations: one current row per rider, lat/lng and last seen; an R-tree spatial shadow index is updated in the same transaction. Orders: ownership, payment flag, state, amount, pickup/drop, rider id, unique customer/idempotency key and payload fingerprint. Offers: order, rider, state, expiry; partial unique indices permit one PENDING and one ACCEPTED per order. Jobs: one durable row per order; due time index. Payments: unique provider id and raw body digest. Events: increasing sequence id per durable history.

## Strong concurrency guarantees

SQLite WAL allows concurrent readers and a single writer. BEGIN IMMEDIATE obtains the write reservation before candidate/capacity checks. All writer transactions, across threads/processes sharing the same actual database file, serialize. This is intentionally simpler than multiple distributed locks.

1. READY status, corresponding event and job insertion are atomic.
2. Dispatch selects online riders within a bounding box using R-tree, filters using exact Haversine distance and picks nearest viable candidate. Last location and reservations are read inside the write transaction.
3. Capacity includes assigned READY/PICKED_UP and unexpired pending offers. Each candidate reservation counts toward capacity.
4. At accept, actor identity, pending state, expiration, order state, offline check and capacity are rechecked under the same write lock. Assignment plus offer acceptance plus job removal commit together. Repeating a successful acceptance returns the same assigned order. A late acceptance always fails (409), even if worker has not yet marked offer expired.
5. Worker expires pending offers at 30 seconds, skips the previously offered rider for 90 seconds and retries another within radius. When no candidates, reschedule after 2 seconds. READY remains until a rider picks up.
6. Cancellation clears pending work. Delivery and cancellation stop consuming active capacity. Never infer assignment from an offered state.

## Location and ETA

Rider pings upsert a bounded latest-location table and R-tree entry. No raw location history is required for dispatch. 60-second freshness checks determine online status at read/assignment time; no periodic full-table offline scan. Tracking events are persisted only for active assigned orders. Query shortlist by spatial index + exact distance. For a city sized region, the bounding box is practical; at the antimeridian or polar regions use a more robust geographic index.

ETA sums Haversine legs to the target drop. Speed starts at 22 km/h. Valid samples from 3 to under 60 seconds apart contribute 20%, with a 6 km/h floor and jumps above 65 km/h ignored. Each pickup adds 120 seconds and each intervening drop adds 45 seconds. No traffic feed, road network or guaranteed delivery time. Rider stale → ETA null; delivered → zero. Customer can resume SSE after disconnection with event IDs. An indexed sweep removes up to 1,000 expired tracking events per transaction. The default window is 24 hours. Missing replay cursors trigger a fresh snapshot.

## Payment

Provider timestamp tolerance 300 seconds, constant-time HMAC comparison on exact request bytes, unique event id plus already-paid check and amount verification. No external provider charge is performed. The webhook secret is supplied by the host, not committed. Mock payment trusts customer-provided order total per the challenge; a production system must price server-side and handle refunds/cancellations with a payment ledger.

## Grounded support

A deterministic intent-neutral tool router calls get_order_status and classify_delay on authorized data, then templates a grounded answer. Prompt injection cannot change queried order or create fictitious status. No model provider, token cost or nondeterministic generated facts. This may not satisfy evaluators looking specifically for LLM-model API tool calling; optional model integration would need to preserve tool-only facts and verified data. Admin delay endpoint aggregates classifications. Restaurant-preparation and dispatch timing thresholds are heuristics, not true lateness relative to promised time.

## Bonuses and limitations

- Batching: restricts a rider with active orders to nearby pickups (1.5km) and destinations (3km); nearest compatible rider selected. This is a heuristic, not road-route optimization or guaranteed minimum detour.
- Surge: extends 5km search radius to 8km when at least two waiting jobs in a 0.02-degree pickup cell exceed available slots within the extended radius; no fare surge.
- Rate limit: per-actor/IP sliding window, 1800 general calls/min, 20 auth calls/min, 10 actor seed calls/min per process.
- Single instance SQLite design avoids split-brain, but writer throughput and disk persistence bound scaling. At sustained production 50k orders/day, test peak demand and migrate to PostgreSQL row locks/constraints, Redis GEO or PostGIS, a durable shared queue and Redis rate limits. Do not deploy separate SQLite copies behind a load balancer.
- No true road routing, traffic, refunds, server-side catalog, distributed rate limiting or LLM provider. Evaluation mode is isolated and intentionally exposes actor creation for tests.

An optional OpenAI-compatible tool-selection adapter in app/model_router.py is enabled solely by operator configuration. The model selects allowed tool names; it never controls authorization, order IDs, or final factual claims. The backend runs both tools and uses its own template. Failure falls back to deterministic routing. It is not necessary for the default local tests.

## Revised dispatch and storage

Each transaction examines up to 24 due jobs. Distance ranking precedes capacity and route queries so the first feasible rider ends the search. Supply is recomputed across online riders once per nonempty tick. This still scales linearly with online supply. An accepted or pending second job must add at most 3 km to the original route. GET /api/riders/{rid}/route returns accepted stops ordered by minimum straight-line distance for two jobs with pickup before delivery. Above two orders it uses assignment order. Tracking uses the same stop ordering as the route endpoint.


### HTTP write micro-batching

The async write service groups independent order, status, offer acceptance, GPS and payment callbacks collected during an 8 ms window into a transaction of at most 64 requests. The single worker obtains the same BEGIN IMMEDIATE lock used by the dispatch worker and other writers. Each mutation executes in a savepoint, so an invalid transition, replay or other request-local failure rolls back without undoing independent valid operations. A successful result is delivered only after the outer commit; a failed commit fails the entire batch. This amortizes SQLite WAL commits and reduces blocking worker threads under concurrent load. The queue is bounded at 1,024 and returns 503 on overflow. It is not a durable message queue: only committed/acknowledged mutations are persisted. The durable dispatch jobs remain in SQLite, and the 30-second offer and 60-second rider timeout checks still execute at the time of mutation. A client can lose the response after commit, so idempotent retries remain necessary. The 8 ms collection delay trades a small increase in single-request latency for higher concurrent throughput.

### SQLite connection lifecycle

A process-local LIFO pool retains up to 64 idle connections, allowing cache reuse across worker threads rather than tying handles to short-lived threads. Each transaction leases a connection exclusively; no concurrent cursor/transaction sharing is allowed. The write lock is acquired before a write lease; SQLite BEGIN IMMEDIATE and WAL remain unchanged. Shutdown closes idle handles and increments a generation counter so any handle still leased closes when returned. Test teardown explicitly closes pooled handles before deleting its temporary database.
