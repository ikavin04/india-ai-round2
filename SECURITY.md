# Security review and deployment boundary

This is a competition backend for synthetic evaluation traffic, not a hardened production payment or delivery system. The review below is a focused source/code and local integration check, not a third-party penetration test.

## Controls exercised

- JWT signature, expiry and live actor/role checks; admin self-registration forbidden.
- Actor/order ownership checks on reads, status updates, rider locations/offers, tracking and support.
- Payment HMAC-SHA256 over the exact raw body; timestamp freshness, strict signature fields, positive non-boolean amount, event deduplication and already-paid guard.
- Atomic state and capacity checks; independent savepoints, responses after commit.
- Request size bounds before framework JSON parsing: 256 KiB for API mutations, 64 KiB for payment webhooks; oversized or streamed bodies return the same 413 error format.
- API responses use no-store, content-type sniffing protection, frame denial and no-referrer. The dashboard sets these headers as well.
- Auth, evaluation and webhook limits are IP-scoped; rotating actor tokens must not bypass the eval/auth limit. Authenticated ordinary API calls are actor-scoped.
- The dashboard sends SSE bearer credentials in the header; active streams stop when their JWT expires. Legacy query-token SSE remains available for compatibility, so avoid it and disable/redact URL logging at all other proxy layers. The Docker command disables Uvicorn access logs.
- Model support chooses only allowed read tools, ignores model arguments/free text and uses authorized order data. If configured, the provider receives customer question text; use synthetic questions only.

## Before public judging

1. Use a random JWT secret, the exact evaluator webhook secret and ENABLE_EVAL=true **only** on a dedicated synthetic instance. Never attach this public test hook or known testing webhook secret to live customer/payment data.
2. Keep all real secrets in host environment variables, not Git, the dashboard, the API response or logs. Rotate any real credential that was ever committed, even if later removed.
3. Use HTTPS and persistent storage, one instance, one worker. Ensure the host forwards SSE without buffering and doesn't sleep during judging. Check /health and /docs.
4. Seed disposable named test logins if required. Keep admin credentials private except where the evaluator needs a test account.
5. Verify the entire public API using scripts/live_test.py --base URL, then the 300-order benchmark on an isolated evaluation dataset. Use a separate fresh instance/database for unrelated production data.
6. On a non-evaluation deployment disable the test endpoint, replace the test webhook secret, use a private provider secret and a real payment ledger.

## Known limitations

The evaluator actor endpoint is intentionally unauthenticated when enabled and creates synthetic tokens. The evaluator's shared webhook secret is a known test value, not a real payment credential. Rate limits are in memory, reset on restart and do not replace edge throttling or distributed abuse protection. Services behind a reverse proxy need trusted proxy/IP configuration. JWTs are valid for seven days; no centralized revocation or refresh-token system is implemented. Real prices, real payments, refunds, identity verification, GPS anti-spoofing, audit retention and disk-loss recovery need additional production controls. The source/history pattern scan cannot prove that no credential of an unknown format was ever exposed. Independent dependency/advisory scanning and a penetration test remain outside the completed review. Public-host API and browser verification passed on December 27, 2026; details are in TEST_RESULTS.md.

## Public repository history check

On December 27, 2026, the reachable public history was scanned across 37 commits and 141 distinct file versions. No suspicious credential path/pattern matches remained. The scan explicitly recognizes the documented template placeholders and local test fixtures; the evaluator-provided mock webhook value is not a real payment credential.

Repeat the check from a complete Git clone:

```bash
python scripts/check_secrets.py HEAD
# Check all local refs including other branches/tags:
python scripts/check_secrets.py -- --all
```

The script checks every reachable file version and historical pathname, commit messages, common provider token formats, JWTs, private keys, credential URIs and literal secret assignments. It returns nonzero when a finding needs review and never prints the matched value. CI checks the complete history of the checked-out revision. Git ignore rules protect common local credential and database filenames against accidental staging; they do not protect files already tracked or a forced add. If a real credential was ever shared, revoke and rotate it even if a pattern check finds nothing. Keep the private deployment environment separate from this public repository.
