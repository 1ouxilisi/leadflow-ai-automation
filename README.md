# LeadFlow — AI Lead Automation (Email → LLM extraction → Human review → CRM)

[![tests](https://github.com/1ouxilisi/leadflow-ai-automation/actions/workflows/tests.yml/badge.svg)](https://github.com/1ouxilisi/leadflow-ai-automation/actions/workflows/tests.yml)

[![Demo](https://img.shields.io/badge/Demo-live-brightgreen)](https://modelscope.cn/studios/hongxin123/leadflow-demo)
[![Video](https://img.shields.io/badge/Video-3%20min-blue)](https://1ouxilisi.github.io/videos/leadflow.html)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB)](https://www.python.org/)

> **Four-project LLM series:** [Spruce RAG](https://github.com/1ouxilisi/spruce-rag-qa) · [TaskPilot](https://github.com/1ouxilisi/taskpilot-langgraph-agent) · LeadFlow (this repo) · [FramePilot](https://github.com/1ouxilisi/framepilot-vision-agent) — all four case studies in one PDF: [case-studies-en.pdf](https://1ouxilisi.github.io/case-studies-en.pdf)

**One-liner:** An inbound lead email hits a webhook, an LLM extracts a validated JSON lead, high-confidence leads sync straight to the CRM, low-confidence ones go to a human review queue, failures go to a dead-letter queue — and duplicate emails never create duplicate leads.

- **Live demo:** [Try LeadFlow on ModelScope](https://modelscope.cn/studios/hongxin123/leadflow-demo)
- **3-min walkthrough video:** [Watch 3-min walkthrough](https://1ouxilisi.github.io/videos/leadflow.html)
- **Evaluation:** [`results/eval_results.md`](results/eval_results.md) — 10-email real-LLM run · 30-email offline run: [`results/eval_results_offline_30q.md`](results/eval_results_offline_30q.md) · router ablation: [`results/ablation.md`](results/ablation.md)
- **Case study (English, 1 page):** [`CASE_STUDY.md`](CASE_STUDY.md)
- **UI preview:** `docs/ui.png` (Streamlit page: New email / Review queue / All leads / Dead letters)

![LeadFlow Streamlit UI](docs/ui.png)

---

## 1. Problem & approach

Sales teams get lead emails in free text. The hard part is not calling an LLM — it's not losing leads, not duplicating them, and not letting bad extractions silently enter the CRM.

1. **Structured, validated extraction** — Pydantic model `LeadExtraction` (company, contact, email, budget min/max, intent score, confidence) is validated before anything is written. Invalid JSON / missing API → dead letter, never a half-written lead.
2. **Confidence routing** — `confidence >= 0.7` → `synced` (auto) ; `< 0.7` → `needs_review` queue, human calls `POST /leads/{id}/confirm` to approve or reject.
3. **Idempotency** — the message key (`message_id` or a hash of from/subject/body) is UNIQUE in SQLite; a duplicate delivery returns `route: duplicate` with the existing lead and writes nothing.
4. **Dead-letter queue with replay** — failed emails are stored with the payload + error, can be inspected and replayed via `POST /dead-letters/{id}/replay`.
5. **Events + notifications** — every step is appended to an `events` table; every notification is logged to JSONL and can optionally POST to a real Lark/Slack webhook (`NOTIFY_WEBHOOK_URL`).
6. **Retry** — extractor retries transient errors before giving up to the dead-letter queue.

## 2. Architecture

```mermaid
flowchart LR
  M[Inbound email JSON] --> W[POST /webhook/lead]
  W --> K{message_id seen?}
  K -- yes --> D[return duplicate]
  K -- no --> E[LLM extract<br/>Pydantic validate]
  E -- error --> DL[(dead_letters)]
  E -- ok --> C{confidence >= 0.7}
  C -- yes --> S[synced → CRM table<br/>+ notify]
  C -- no --> R[needs_review queue]
  R --> H[POST /leads/id/confirm]
  H -- approve --> S
  H -- reject --> X[rejected]
  DL --> RP[POST /dead-letters/id/replay]
```

An importable n8n wrapper (`n8n/leadflow_workflow.json`: Webhook → HTTP Request → IF needs_review → Feishu notify) is included for teams that want n8n as the front door; the HTTP node sends `X-Webhook-Secret` from the n8n environment variable `LEADFLOW_WEBHOOK_SECRET`.

## 3. Evaluation results

30 emails in `eval/sample_emails.jsonl` (15 auto, 10 needs_review, 5 dead_letter), expanded from the original 10.

| Mode | Routing accuracy | Idempotency | Dead-letter replay |
| --- | --- | --- | --- |
| Offline deterministic extractor (`--offline`, 30 emails) | 30/30 = 100% | PASS | PASS |
| Real LLM (`deepseek-ai/DeepSeek-V4.1-Flash`, 10 emails) | 10/10 = 100% | PASS | PASS |

Real-LLM run: 2026-12-16 via OpenAI-compatible endpoint on the original 10 emails; includes Pydantic validation, confidence routing, duplicate mail and dead-letter replay. The 30-email set has an offline run only so far (`results/eval_results_offline_30q.md`); re-run `scripts/evaluate.py` with an API key for the real-LLM numbers on all 30.

Run: `python scripts/evaluate.py --offline` or `python scripts/evaluate.py` (needs `.env`) → writes `results/eval_results.md`.

**Router ablation + threshold sweep** (`python scripts/ablation.py`, 30 emails, offline; `results/ablation.md`):

| Router | Routing accuracy | Auto precision | Auto recall |
| --- | --- | --- | --- |
| Keyword-grep baseline (no extraction) | 25/30 = 83% | 78% | 93% |
| Always-auto baseline (no confidence gate) | 20/30 = 67% | 60% | 100% |
| **Field extraction + confidence gate (shipped, t = 0.70)** | **30/30 = 100%** | **100%** | **100%** |

| Threshold | Routing accuracy | Misrouted | Failure mode |
| --- | --- | --- | --- |
| 0.50 | 26/30 = 87% | 4 | incomplete leads → auto |
| **0.70 (shipped)** | **30/30 = 100%** | **0** | — |
| 0.85 | 25/30 = 83% | 5 | actionable leads → review |

`0.7` fits the extractor's confidence formula (0.95 − 0.20 per missing field); the sweep shows what
happens on either side. See `CASE_STUDY.md` for the one-page write-up.

### Synthetic pilot (offline, no real users)

To test reliability beyond the 10-email smoke set, `scripts/synthetic_pilot.py` generates 200 deterministic synthetic emails, injects 40 duplicate deliveries, and replays 20 repaired dead letters against a temporary SQLite database.

| Metric | Snapshot (`seed=42`) |
| --- | --- |
| Expected route matches | 240/240 = 100% |
| Duplicate deliveries suppressed | 40/40 |
| Dead-letter replays resolved and ingested | 20/20 |
| Leads stored (one per valid unique message) | 213 / 213 expected |
| Open dead letters | 7 / 7 expected |
| In-process throughput (deterministic fake extractor) | ~147 deliveries/sec |

Full report: [`results/synthetic_pilot_report.md`](results/synthetic_pilot_report.md). Run: `LLM_FAKE=1 python scripts/synthetic_pilot.py`.

> Synthetic data only: this is an offline state-invariant and recovery regression check, not real-user validation, an HTTP load test, or an estimate of real LLM latency/cost.

## 4. API

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/webhook/lead` | `X-Webhook-Secret` | ingest an email JSON (`from`, `subject`, `body`, optional `message_id`); validated by `EmailPayload` (body ≤20k chars) |
| GET | `/leads?limit=50&offset=0` | `X-API-Token` | paginated list of leads + status (`limit` 1–200) |
| POST | `/leads/{id}/confirm` | `X-API-Token` | `{"approve": true}` → synced, `false` → rejected |
| POST | `/dead-letters/{id}/replay` | `X-API-Token` | atomically claim an `open` dead letter and replay it; `409` if not open |
| GET | `/health` | none | liveness check |

OpenAPI UI is available at `/docs` (send `.env`-configured tokens via the Authorize/header controls).

Browser UI: `LLM_FAKE=1 streamlit run app/ui.py` — submit an email, work the review queue, browse leads and replay dead letters (in-process demo, not gated by API secrets).

## 5. Quick start

```bash
git clone https://github.com/1ouxilisi/leadflow-ai-automation.git && cd leadflow-ai-automation
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# offline (no API key): deterministic extractor
LLM_FAKE=1 python scripts/evaluate.py --offline
pip install -r requirements-dev.txt && LLM_FAKE=1 pytest -q

# run the service (set LLM_FAKE=1 for offline, fill secrets + optional LLM key in .env)
cp .env.example .env
export WEBHOOK_SECRET=change-me-webhook-secret API_TOKEN=change-me-api-token
LLM_FAKE=1 uvicorn app.main:app --reload
curl -X POST localhost:8000/webhook/lead -H 'Content-Type: application/json' \
  -H "X-Webhook-Secret: $WEBHOOK_SECRET" \
  -d '{"message_id":"m1","from":"a@b.com","subject":"咨询","body":"我们是昆明云杉科技有限公司，想采购知识库，预算 5 到 8 万，邮箱 zhang@yunshan.com"}'
curl localhost:8000/leads -H "X-API-Token: $API_TOKEN"
```

### API guardrails

- Both secrets are **required by default**: `/webhook/lead` returns `503` if `WEBHOOK_SECRET` is unset, and `/leads`, `/confirm`, `/replay` return `503` if `API_TOKEN` is unset (`401` on missing/wrong header). `/health` stays open. Generate real values with `openssl rand -hex 24`.
- Request bounds: `from` ≤320, `subject` ≤500, `body` ≤20,000 chars, JSON body ≤128 KB; invalid payloads return `422` with FastAPI/Pydantic validation errors.
- Reliability: SQLite runs in WAL mode with `busy_timeout`, connections are always closed/rolled back on errors, duplicate inserts are handled as `duplicate`, review decisions use an atomic `WHERE status='needs_review'` transition, and dead-letter replay atomically claims an `open` row (with `retry_count`).
- In-process rate limit: 60 requests/minute per IP on the webhook (`RATE_LIMIT_PER_MINUTE`, `0` disables it).
- LLM calls use a 30 s timeout and at most 1 SDK retry (`LLM_TIMEOUT_S`, `LLM_MAX_RETRIES`).
- Delivery: notifications are always logged to `data/notifications.jsonl`, and are also sent through `NOTIFY_WEBHOOK_URL` (Lark/Slack/generic) and/or SMTP when `SMTP_HOST` + `SMTP_TO` are configured. When `CRM_WEBHOOK_URL` is set, each locally synced lead is exported as structured JSON (without the raw email body) with optional `Authorization: Bearer CRM_WEBHOOK_TOKEN`; export failures are recorded as `crm_export_failed` and never roll back the local sync.

Docker: fill `.env` (`WEBHOOK_SECRET`, `API_TOKEN`), then `docker compose up --build` (API on `:8000`, Streamlit UI on `:8501`, shared SQLite volume).

Tests: 22 tests covering API auth/validation/pagination, concurrent duplicate delivery, atomic review decisions, concurrent dead-letter replay, notification failure handling, SMTP delivery, and CRM webhook export/audit. CI runs Ruff, pytest with coverage, offline evaluation, and a Docker build check.

## 6. Project structure

```
app/
  config.py     # env, paths, confidence threshold
  store.py      # SQLite (WAL, atomic state transitions): leads / dead_letters / events + notify
  extractor.py  # Pydantic schema, real LLM + scripted fake extractor, retry
  pipeline.py   # process_email / confirm_lead / replay_dead_letter (race-safe claims)
  security.py   # token/body/rate-limit helpers
  integrations.py  # optional SMTP notifications + external CRM webhook export
  main.py       # FastAPI endpoints (EmailPayload validation, required secrets)
  ui.py         # Streamlit UI: new email / review queue / all leads / dead letters
n8n/leadflow_workflow.json  # importable n8n front-door wrapper (sends webhook secret header)
eval/sample_emails.jsonl    # 30 test emails with expected routes
scripts/evaluate.py         # offline/real-LLM evaluation
scripts/ablation.py         # router baselines + confidence-threshold sweep
scripts/synthetic_pilot.py  # synthetic duplicate + dead-letter recovery pilot
results/eval_results_offline_30q.md  # 30-email offline run
results/ablation.md
results/synthetic_pilot_report.md  # committed snapshot (synthetic data only)
CASE_STUDY.md               # 1-page English case study
tests/test_pipeline.py, tests/test_api.py, tests/test_notify.py, tests/test_integrations.py
Dockerfile, docker-compose.yml
```

## 7. Design decisions & trade-offs

| Decision | Why | Alternative |
| --- | --- | --- |
| SQLite + UNIQUE message_id for idempotency | Zero-ops, atomic duplicate protection | Redis SETNX (more infra) |
| Pydantic validation before insert | Bad LLM output never reaches CRM | Regex checks (fragile) |
| Confidence threshold routing | Cheap human-in-the-loop where it matters | LLM self-check (costly) |
| Dead-letter table + replay endpoint | Failures are visible and recoverable | Log-and-forget |
| Scripted fake extractor (`LLM_FAKE=1`) | Deterministic tests/eval without a key | Mocking HTTP (brittle) |

## 8. Limitations & next steps

- Notification is always logged to `data/notifications.jsonl`; set `NOTIFY_WEBHOOK_URL` (+ `NOTIFY_WEBHOOK_FORMAT=lark|slack|generic`) for webhook delivery, or `SMTP_HOST`/`SMTP_PORT`/`SMTP_USER`/`SMTP_PASSWORD`/`SMTP_FROM`/`SMTP_TO` for real email. Failed deliveries are logged (`delivery` / `email_delivery` error) and never break lead processing.
- The local SQLite `leads` table remains the source of truth; `CRM_WEBHOOK_URL` adds a generic JSON webhook export (e.g. via Zapier/Make or a CRM ingestion endpoint), not a vendor-native OAuth connector. Export failures are audited in `events` as `crm_export_failed`; the review queue is a single-user Streamlit page without login/role control.
- Confidence is model-stated (not calibrated), and there is no feedback loop yet that feeds human review decisions back into calibration or a refreshed eval set.
- A failed replay is marked `failed` (with its `retry_count`) rather than retried in a background worker; add a scheduled retry queue with backoff for production.
- Guardrails are single-node: the rate limiter is in memory per worker, SQLite is a single-node database, and there is no per-tenant isolation, PII retention policy, or structured audit export yet.
- The 30-email evaluation is self-authored (the real-LLM run covers the original 10 emails only), with no held-out split or human review; offline evaluation runs in CI, while the real-LLM run is manual and not re-verified on every push.

## License

MIT
