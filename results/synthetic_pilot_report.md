# Synthetic Pilot — LeadFlow

> **Scope:** deterministic synthetic data only. No real users, customers, emails, or production traffic. This is an offline reliability/regression check, not proof of market demand or real-world accuracy.

## Workload

| Item | Count |
| --- | --- |
| Unique synthetic emails | 200 |
| Duplicate deliveries injected | 40 |
| Valid dead letters replayed | 20 |
| Total deliveries processed | 240 |

## Results

| Metric | Result |
| --- | --- |
| Expected route matches | 240/240 = 100.0% |
| Duplicate deliveries suppressed | 40/40 |
| Dead-letter replays resolved and ingested | 20/20 |
| Leads stored | 213 (expected 213) |
| Open dead letters | 7 (expected 7) |
| Duplicate/idempotency invariant | PASS |
| In-process throughput | 146.9 deliveries/sec |
| Per-delivery latency p50 / p95 | 6.24 ms / 8.46 ms |
| Total elapsed | 1634.2 ms |

## Route breakdown

| Route | Count |
| --- | --- |
| auto | 177 |
| dead_letter | 7 |
| duplicate | 40 |
| needs_review | 16 |

## Boundaries

- Uses the deterministic offline extractor (`LLM_FAKE=1`), so latency and cost do not represent a real LLM.
- Runs in-process against a temporary SQLite database; this is not an HTTP, multi-user, or network load test.
- Synthetic scenarios are self-authored and cannot replace external users, paid pilots, or human review.
- The purpose is to show reproducible failure handling and state invariants under a larger simulated workload.

Run:

```bash
LLM_FAKE=1 python scripts/synthetic_pilot.py --unique 200 --duplicates 40 --recoveries 20
```
