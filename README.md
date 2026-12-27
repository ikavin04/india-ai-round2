# Tomato Live

A backend-first food order dispatch and real-time tracking service, designed against the Round 2 Tomato Live brief. The web landing page is an optional tracking console; the API is the product.

**Evaluation deployment:** [Tomato Live](https://3-25-76-34.sslip.io) · [OpenAPI docs](https://3-25-76-34.sslip.io/docs) · [Health](https://3-25-76-34.sslip.io/health)

Verified on December 27, 2026: the deployed backend passed 18/18 HTTP regression checks, including live tracking and grounded multilingual support. The deployed Gemini provider produced valid tool selections in English, Tamil and Tanglish (Tanglish succeeded on retry after a verified fallback). See [TEST_RESULTS.md](TEST_RESULTS.md) for the distinction between live and isolated results.

## Run locally

Python 3.12+, SQLite with R-tree enabled, and the dependencies in requirements.txt.

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

Copy `.env.example` to `.env` for Docker Compose. Configure a **random** JWT_SECRET (at least 24 characters), WEBHOOK_SECRET and ENABLE_EVAL=true for the isolated judging environment. PowerShell example (substitute the payment secret from the evaluator brief):

```powershell
$env:JWT_SECRET = python -c "import secrets; print(secrets.token_hex(32))"
$env:WEBHOOK_SECRET = "<value from evaluator brief>"
$env:ENABLE_EVAL = "true"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Linux/macOS:

```bash
export JWT_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export WEBHOOK_SECRET='<value from evaluator brief>'
export ENABLE_EVAL=true
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Or fill .env and run `docker compose up --build`. Open http://localhost:8000/ for live operations, /docs for Swagger and /health for health.

## Deployment

1. Create a **new public GitHub repository** after the brief unlock, initialize the extracted source, and commit in your real workflow. Do not fake commit history, and do not commit .env, tokens, provider secrets or DB files.
2. Deploy the Dockerfile on a host with HTTPS, long-lived SSE support, a persistent writable filesystem and an always-on instance. A Render Blueprint is included but its provisioned service/disk may cost money; verify host pricing and uptime before choosing. A single instance with one Uvicorn worker is recommended.
3. Set JWT_SECRET (random), WEBHOOK_SECRET (the exact test secret supplied in the evaluation brief), ENABLE_EVAL=true, DB_PATH=/data/tomato.db, and PORT if required by the platform.
4. Ensure the mounted persistent disk is writable by container UID 1000 (or adjust the volume permissions). Verify /health and /docs on the issued live URL in incognito. Run the simulator against that URL. Keep the host running through January 31, 2027.
5. Disable ENABLE_EVAL on any non-evaluation environment. The evaluator endpoint intentionally issues test actor JWTs without credentials, so never connect it to real customer data. Avoid publicly exposing the webhook secret; it is intentionally known to the evaluator.

## Test accounts and login

The exact evaluator endpoint makes isolated actors dynamically with usable tokens:

```json
{"riders":2,"restaurants":1,"customers":1,"near":{"lat":11.0168,"lng":76.9558},"rider_capacity":2}
```

POST to /api/eval/actors and copy the returned actor token into Swagger's Authorize dialog. All API calls except health/docs, register/login, eval actor setup and webhook use Bearer JWT authentication (SSE also accepts token query for EventSource, but the dashboard uses the header to avoid query log leakage).

To create named demo logins, set a locally chosen DEMO_PASSWORD and run `python -m scripts.seed --name demo-admin --role admin`. Repeat for demo-customer, demo-restaurant, demo-rider with the respective roles and optionally a different password. Log in with POST /api/auth/login, body {"username":"demo-admin","password":"<your configured password>"}. No demo passwords are committed; provide disposable test login credentials in submission notes if needed. Customer/restaurant/rider may self-register in this demo; admin is seeded locally.

## Required API contract

| Method | Path | Permission / Input |
| --- | --- | --- |
| POST | /api/eval/actors | evaluator flag, exact body above |
| POST | /api/orders | customer, Idempotency-Key, restaurant_id, total or priced items, pickup/delivery optional for seeded actors |
| POST | /api/orders/{id}/status | actor scoped to order, {"status":"ACCEPTED"} etc. |
| POST | /api/riders/{id}/location | rider, {"lat":11.0168,"lng":76.9558} |
| GET | /api/riders/{id}/offers | rider; offers have offer_id, order_id, expires_at |
| POST | /api/riders/{id}/offers/{offerId}/accept | rider who owns offer |
| GET | /api/orders/{id} | authorized participant |
| GET | /api/orders/{id}/track | customer/admin SSE |
| POST | /api/payments/webhook | HMAC signed raw body |
| POST | /api/support/ask | authorized participant, {"order_id":"...","question":"where is my order?"} |
| GET | /api/admin/delays | admin only |
| GET | /docs | OpenAPI |
| GET | /health | service health and queue depth |

Order creation example: `{"restaurant_id":"<restaurant UUID>","total":150,"items":[{"name":"Meal","price":150,"quantity":1}],"pickup":{"lat":11.0168,"lng":76.9558},"delivery":{"lat":11.021,"lng":76.960}}`. Idempotency key is scoped to the customer; reuse with a changed payload → 409.

All order responses contain id, status, total, paid, rider_id, rider_location, eta_seconds. Payment succeeds before the restaurant accepts. Cancellation allowed before pickup; delivered/cancelled are terminal. Riders can only advance their assigned orders. Errors use {"error":{"code":"...","message":"..."}}.

Webhook body: {"id":"event-uuid","type":"payment.succeeded","data":{"order_id":"order-uuid","amount":150}}. Header X-Signature: t=UNIX,v1=HEX. Sign exact timestamp + "." + raw request body with HMAC-SHA256. A 5-minute symmetric window blocks old/future signatures; repeated event IDs are 409 with no side effect. A second payment for the same order is 409.

SSE emits JSON on default message events, an event field describes snapshot/status/location/payment/etc., and event IDs are durable. Reconnect using Last-Event-ID. Tracks stale rider locations and returns unknown ETA when stale. The ETA follows planned stops using smoothed rider speed and straight-line leg distances.

## Run quality gates

```bash
python -m unittest discover -s tests -v
python scripts/check_secrets.py HEAD
python scripts/simulate.py --base http://127.0.0.1:8000 --orders 200 --riders 100
python scripts/simulate.py --base http://127.0.0.1:8000 --orders 300 --riders 100 --timeout 120
```

Simulator reads WEBHOOK_SECRET from the environment and requires ENABLE_EVAL=true on target. It moves riders every five seconds, sends signed payment webhooks, prepares orders and completes deliveries to free capacity. Do not run against real customer data. Simulator accelerates pickup/delivery for stress testing (not a physical-world delivery duration).

## Feature status against evaluation

| Requirement | Implementation / Caveat |
| --- | --- |
| M1 | JWT, four roles, ownership and shared error schema, OpenAPI |
| M2 | Transactional idempotency, state transition guards |
| M3 | SQLite R-tree bounding box with exact Haversine check; last-seen freshness |
| M4 | Persistent jobs, background worker, expiring offers, transactional acceptance and capacity |
| M5 | SSE with durable event replay, automatic dashboard reconnection, batch-aware ETA and bounded event retention |
| M6 | Raw-body HMAC, freshness, event id uniqueness, amount validation |
| M7 | Gemini-driven selection of whitelisted read tools (verified live), grounded English/Tamil/Tanglish templates, contextual follow-ups, local guard and deterministic fallback |
| G1 | Integration tests including duplicate creation, parallel offer acceptance, capacity, expired offers |
| G2 | Configurable concurrent moving rider simulator |
| Bonus | Route-compatible assignment heuristic, demand-aware dispatch radius, in-process rate limit; not optimized road routing or global distributed throttling |

## AI usage log

- ChatGPT generated an initial architecture, implementation, dashboard, tests and documentation from the evaluator brief.
- ChatGPT ran local tests and revised failures. The source is not independently authored by the participant.
- Participant must review the code line by line, run it in their environment, verify deployment and edit/extend any parts they personally understand. Record actual tools, changes and tests honestly in the commit history and final submission. No claim of independently writing every line should be made if it is inaccurate.

See ARCHITECTURE.md for design decisions and WALKTHROUGH.md for practice questions.

### Optional model-driven tool selection

Set SUPPORT_MODEL_URL to a trusted OpenAI-compatible chat-completions endpoint, SUPPORT_MODEL to its model name and SUPPORT_API_KEY if required. The model receives the question and tool definitions (not order rows), chooses tool names, and the backend executes only the whitelisted functions against the authenticated order. Both critical tools always run, even if the model is unavailable. The final answer is a verified template, not unconstrained generated text. The default path requires no external AI service. The deployed evaluation instance uses Gemini through the OpenAI-compatible endpoint; valid model tool selection was verified live in all three supported languages. Provider failures fall back to the same authorized tools and grounded templates. Configure any provider credentials privately; never place a real key in .env.example.

GET /api/riders/{rid}/route returns the rider's current delivery stops and distance_km. For two orders the planner evaluates all valid pickup/drop sequences. Surge expands the search when at least two waiting orders in a pickup cell exceed nearby available rider capacity. Rate limiting groups signed requests by actor and other traffic by IP. Run the tests on an isolated database.

### Multilingual support demonstration

POST /api/support/ask with order_id, question and optional language (auto, en, ta, tanglish). Try “ஏன் தாமதம்?” then “now?” on the same order. Context preserves language and topic for 30 minutes per actor and order. Each answer reads current facts. The dashboard shows routing and both executed tools. Admin JWTs can inspect GET /api/admin/support/logs for the latest 100 trace summaries. Records older than seven days are purged on the next support request. Questions, credentials and coordinates are excluded from these logs.

Language detection and responses use local rules and templates. Configure the optional model via private environment variables only. It receives question text, so use synthetic demo questions. The model may prioritize the two allowed read tools. Any suggested arguments and free text are ignored. Both tools always run. local_guard indicates a suspicious prompt handled locally. deterministic_fallback indicates missing tool output or a provider error. deterministic means no model was configured. model_tool_selection indicates a valid model selection. Classifications describe observations, not confirmed causes of lateness.

AI usage update: ChatGPT implemented localization, scoped context, guard rules, dashboard traces and simulated outage tests.

### Operations watch

Seed an admin using the login instructions above. Paste the admin JWT in Operations watch and refresh, or GET /api/admin/operations. Kitchen preparation estimates use the last 30 observed acceptance-to-ready intervals, defaulting to 15 minutes without history. READY_SOON is an advisory three-minute warning. Only READY authorizes offers. Zone forecasts weight the four latest 15-minute paid noncancelled order counts 4:3:2:1 in 0.02-degree cells. Free slots are a snapshot and the gap is indicative. GPS jumps exceeding 500 m and 150 km/h between samples 3–60 seconds apart are review signals only. Initial evaluation coordinates may cause false positives. No automatic penalties.

Assigned riders can POST /api/orders/{id}/release before pickup. Every five seconds the worker repairs missing jobs, releases stale pre-pickup assignments and expires stale pending offers. After pickup, custody stays with the rider. Contact the rider manually. SSE delay_alert events cover kitchen waits over ten minutes, unassigned READY waits over 30 seconds and stale post-pickup GPS. Admin recommendations are deterministic. GPS review records currently require operator retention management. Predictions have no accuracy guarantee. ChatGPT implemented this operations extension and simulated recovery tests.

### Isolated Windows stress test

From the project root run `.\\.venv\\Scripts\\python.exe scripts/stress_local.py` in PowerShell. This starts a separate server on a random loopback port with a temporary database, no reload or access logging, and a 15-second HTTP keep-alive. It exercises the same API with 300 orders, 100 moving riders and a 120-second deadline including verification. Existing demo orders remain untouched. The simulator limits concurrent HTTP connections to 32 while all 100 rider tasks run, staggers polling and avoids duplicate startup pings. The 30-second offer lifetime is unchanged. Use scripts/simulate.py separately for deployment testing on an isolated evaluation instance.

### Windows throughput and latency diagnostics

The HTTP simulator assigns separate concurrency budgets to order creation, rider acceptance/pickup/delivery, GPS heartbeats and offer polling. Every rider polls for offers independently (1.5 seconds between polls by default) and attempts location updates every five seconds on a separate task. All orders still go through the standard API, signed webhooks and state machine. The final report includes request counts and p50/p95 latency by workload group. Queue p95 measures waiting in the client semaphore, HTTP latency measures the request/response round trip, and server p95 uses the backend timing header. Readiness-to-accept timing includes dispatch and rider polling. Use the optional --poll-interval argument to test more aggressive polling with scripts/simulate.py. Neither the acceptance deadline nor the 120-second benchmark deadline is extended.

SQLite WAL uses synchronous=NORMAL by default. Transactions remain atomic and isolated, and ordinary process crashes are recoverable. A sudden power or operating-system failure can lose recently acknowledged commits. Set DB_SYNCHRONOUS=FULL in your deployment environment for one WAL sync per commit and stronger durability. On a local Windows machine, test FULL with `$env:DB_SYNCHRONOUS = "FULL"` before running scripts/stress_local.py. Remove that environment variable to return to the default. The isolated stress runner prints the chosen setting. Choose the policy based on actual disk performance and data durability requirements. Production payment systems should use a durable payment ledger and reconciliation.

### Low-latency HTTP benchmark

Install the updated requirements to enable the default aiohttp transport, then run the same isolated 300-order test. The runner uses dedicated persistent connection pools for each request type (16 order, 20 delivery, 24 GPS, 24 offer polling, 20 verification maximum concurrent requests). The alternative `python scripts/stress_local.py --transport httpx` uses the same workload and pool limits for comparison. The 1.5-second offer polling interval, five-second GPS schedule, 30-second offer expiry and overall 120-second benchmark deadline remain unchanged. Missing GPS slots are counted rather than producing a burst of duplicate updates. Reported gap p95 and max use server timestamps between successive acknowledged updates. The schedule-to-ack p95 includes client scheduling/queue and HTTP time. Short benchmarks can have few repeat-location samples. Review the sample counts, skipped slots and gaps over six seconds; network scheduling makes an exact five-second arrival interval impractical.

API request middleware now validates a bearer JWT once per request, passes verified claims only in request-local scope and checks the actor's current database row and token expiry in the authenticated handler. It preserves the existing rate limits and timing header and avoids the extra task group used by the former HTTP middleware.

### Larger isolated stress runs

The default test remains 300 orders and 100 riders with a 120-second deadline. For a larger benchmark, run `python scripts/stress_local.py --orders 1000 --riders 300 --timeout 120`. These options are forwarded to the simulator; each run creates and cleans up a temporary database. The evaluation actor endpoint accepts at most 500 riders per request. Use `--poll-interval` to vary offer polling without changing the server's offer expiry. This test uses accelerated deliveries and the same standard HTTP endpoints as the smaller workload.

### Batched database writes under concurrent load

The order creation, status, location, offer acceptance and payment endpoints now submit their validated write callbacks to a bounded, asynchronous writer queue. An 8 ms collection window groups up to 64 independent HTTP mutations into one SQLite transaction (queue limit 1,024). SQLite savepoints isolate rejected requests; a successful HTTP response is sent only after the outer commit completes. The dispatch worker uses the same write lock and retains its separate durable jobs table. Queue saturation returns a consistent 503 error rather than silently dropping pings or payments. Unacknowledged requests interrupted by a crash may need retrying; creation and payment deduplication still apply.

The simulator scales the GPS and offer-poll connection limits with rider count (100 riders: 24/24; 300 riders: 75/38, bounded at 96/64). It still attempts each GPS ping independently every five seconds and uses the same 120-second limit. Final order verification checks both delivered status and the persisted rider assignment against the observed acceptance result.

### Crash recovery verification

Run `python scripts/recovery_local.py` from the repository root. The script creates a temporary database and random loopback port, creates three paid orders with two capacity-one riders, kills only its own test server while one order is picked up and another has a pending offer, then restarts using the same database and secrets. It exercises the real HTTP API and checks idempotency, payment replay protection, preserved rider assignment/GPS, SSE event replay, pending offers, waiting-job dispatch and completion after restart. The final SQLite integrity and row-count checks verify the three delivered orders, accepted offers, payments and empty dispatch queue. No live/demo data is modified. This tests abrupt process termination **after acknowledged operations**, not sudden power loss or loss of the database disk; pending offers are expected to remain unexpired during the brief restart.

### Security and deployment smoke test

See SECURITY.md for the evaluation-only security boundary, controls, and remaining production limitations. Mutation requests are capped at 256 KiB (payments 64 KiB). The dashboard and API prefer bearer authentication in headers and avoid URL credentials.

After configuring the private environment and deploying on a persistent HTTPS host, run:

```powershell
# Set WEBHOOK_SECRET in this shell (or load it from your private .env).
python scripts/live_test.py --base https://YOUR-LIVE-SERVICE
python scripts/simulate.py --base https://YOUR-LIVE-SERVICE --orders 300 --riders 100 --timeout 120
```

Both scripts create synthetic test data. Do not run against real users or payments. The live smoke test accepts HTTPS remote URLs and local loopback HTTP, verifies the required lifecycle, authenticated SSE and support paths, and writes its report under the ignored .venv directory. If using the optional model, verify actual routing in the response; a verified fallback also operates without a provider.

### Reliability checks and deployment

- Dashboard streaming retries transient failures after 1, 2, 4, 8 and then 15 seconds, retaining the last event ID. A 40-second silence triggers reconnect. Manual disconnect and authorization errors stop retries. Test with Node 20+ using `node tests/reconnect.cjs`.
- `EVENT_RETENTION_HOURS` defaults to 24. Pruning affects SSE events only. Missing cursors receive current state. The latest position remains available. Older GPS reviews are a separate dataset.
- `/health` returns HTTP 503 for a dead worker or a worker without a successful tick in ten seconds. Inspect `dispatch_worker` and `oldest_overdue_seconds`. Heartbeat measures loop progress, not rider availability.
- Surge compares waiting orders per 0.02-degree pickup cell to available slots in the expanded radius. At least two waiting jobs are required. The rider still must satisfy route and capacity checks.
- For the existing EC2 Docker setup only, run `bash scripts/deploy_ec2.sh` after pulling main. It checks the volume, builds the image, creates a verified database copy, restarts the service and restores the prior container if readiness fails. Expect brief downtime. Keep .env outside git. Backups on the same volume do not protect against disk loss. Copy them to private off-host storage.
- To rehearse recovery offline, run `python scripts/backup.py restored.db --source backup.db` with a new destination and start an isolated instance on that copy. Never overwrite a running database. A larger accelerated stress run uses `python scripts/stress_local.py --orders 1000 --riders 300`. This does not establish 24-hour capacity.

AI usage log update: ChatGPT assisted with the retry logic, OpenAPI, ETA, local surge calculation, retention, monitoring, backup, deployment and regression tests. Review the assumptions in ARCHITECTURE.md before the walkthrough.

### Credential hygiene

The repository includes placeholders only in .env.example. Keep actual JWT, provider and webhook values in private deployment configuration. Run `python scripts/check_secrets.py HEAD` in a full Git clone to check reachable history, including filenames, known credential patterns and literal secret assignments. GitHub Actions runs this check with complete history. Findings report paths and rule names without printing credential values. See [SECURITY.md](SECURITY.md) for the scope of the check and the synthetic evaluation boundary.
