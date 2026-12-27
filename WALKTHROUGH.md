# 20-minute walkthrough practice

Do not memorize unsupported claims. Run the project, inspect each file, and explain actual trade-offs.

1. **0–3 minutes:** Show live /health, /docs, architecture and the seven rubric items. Explain why one deployable with SQLite WAL/R-tree was chosen.
2. **3–6 minutes:** Seed actors, authenticate, create an order twice with one key; show same ID and rejected illegal transition.
3. **6–9 minutes:** Walk through app/main.py webhook function: exact raw body HMAC, timestamp, amount, unique event ID. Show ACCEPTED fails until payment.
4. **9–13 minutes:** Show app/dispatch.py and app/db.py. READY inserts job, worker chooses nearest online rider; BEGIN IMMEDIATE serializes check/offer/accept. Show parallel tests and explain the difference between pending and active capacity.
5. **13–15 minutes:** Explain expired offer acceptance: current timestamp is checked inside write transaction; 409 regardless of whether background worker already expired it. Worker retries other riders.
6. **15–17 minutes:** Explain R-tree shortlist, Haversine exact check, one latest location per rider, 60-second offline rule. Demonstrate tracking console with location updates and ETA.
7. **17–19 minutes:** Support calls the two actual data tools; show unknown ETA and no invented status. Explain the deterministic support trade-off.
8. **19–20 minutes:** Show simulator results, production limitations and honest AI usage.

## Questions to answer in your own words

- Why does a Python mutex alone not prevent double assignment across independent worker processes? What protects this implementation instead?
- What happens if two riders accept the same order or one rider accepts two offers simultaneously?
- Why reserve pending capacity? How is it released?
- What if an order is cancelled during dispatch?
- What happens if the server restarts with pending jobs?
- Why hash the request payload alongside Idempotency-Key?
- Why verify HMAC against raw bytes, not parsed/reformatted JSON?
- What if the exact signed webhook is replayed? What if a new event ID targets a paid order?
- Why use SQLite R-tree instead of scanning every location row?
- Why is SSE enough when clients only need server-to-client updates?
- How is ETA computed and what are the limits?
- How does support distinguish confirmed data from guesses?
- What are the tested limits versus production assumptions?
- Which parts did ChatGPT generate, and what did you verify, modify or learn?
