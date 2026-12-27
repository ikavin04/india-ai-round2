# Local verification

These are local results in the provided Python environment, not third-party scores or production-host measurements.

- Integration suite: 8 tests passed (authorization, parallel create, signed payment/replay, parallel accept/capacity, expired and offline rider, nearest rider, model tool whitelist via mock, tracking and grounded support).
- SSE smoke test via an actual local Uvicorn HTTP server: authenticated snapshot and rider location update passed; ETA returned 200 seconds.
- Initial HTTP simulator: 300 orders, 100 moving riders, 300 delivered, 300 unique assigned, 38.78 seconds elapsed; mean ready-to-accept 3.616 seconds; no simulator-observed errors. Subsequent source changes added pending-offer route compatibility and optional model tool selection.
- No Docker host or public cloud deployment has been verified here. Benchmark does not represent rider travel speeds; simulated delivery is accelerated.
- Final HTTP simulator after code changes: 300 orders, 100 moving riders, 300 delivered, 300 unique assigned, 34.56 seconds elapsed; mean ready-to-accept 3.688 seconds; zero simulator-observed errors.
Revised route planner and dispatch run with default WAL durability: 11 tests passed, 300 deliveries with 100 riders in 43.36 seconds, 3.799s mean ready to acceptance. Database audit found 300 accepted offers and 300 distinct accepted orders. Earlier timings above are historical. The revised workload was slower than the previous run.
