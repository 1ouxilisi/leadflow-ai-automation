# LeadFlow — AI Lead Automation (Email → LLM extraction → Human review → CRM)

[![tests](https://github.com/1ouxilisi/leadflow-ai-automation/actions/workflows/tests.yml/badge.svg)](https://github.com/1ouxilisi/leadflow-ai-automation/actions/workflows/tests.yml)

[![Demo](https://img.shields.io/badge/Demo-live-brightgreen)](https://modelscope.cn/studios/hongxin123/leadflow-demo)
[![Video](https://img.shields.io/badge/Video-3%20min-blue)](https://1ouxilisi.github.io/videos/leadflow.html)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB)](https://www.python.org/)

**One-liner:** An inbound lead email hits a webhook, an LLM extracts a validated JSON lead, high-confidence leads sync straight to the CRM, low-confidence ones go to a human review queue, failures go to a dead-letter queue — and duplicate emails never create duplicate leads.

- **Live demo:** [Try LeadFlow on ModelScope](https://modelscope.cn/studios/hongxin123/leadflow-demo)
- **3-min walkthrough video:** [Watch 3-min walkthrough](https://1ouxilisi.github.io/videos/leadflow.html)
- **Evaluation:** [`results/eval_results.md`](results/eval_results.md) — 10 emails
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

An importable n8n wrapper (`n8n/leadflow_workflow.json`: Webhook → HTTP Request → IF needs_review → Feishu notify) is included for teams that want n8n as the front door.

## 3. Evaluation results

10 sample emails in `eval/sample_emails.jsonl` (5 auto, 4 needs_review, 1 dead_letter).

| Mode | Routing accuracy | Idempotency | Dead-letter replay |
| --- | --- | --- | --- |
| Offline deterministic extractor (`--offline`) | 10/10 = 100% | PASS | PASS |
| Real LLM (`deepseek-ai/DeepSeek-V4.1-Flash`) | 10/10 = 100% | PASS | PASS |

Real-LLM run: 2026-12-16 via OpenAI-compatible endpoint; includes Pydantic validation, confidence routing, duplicate mail and dead-letter replay.

Run: `python scripts/evaluate.py --offline` or `python scripts/evaluate.py` (needs `.env`) → writes `results/eval_results.md`.

## 4. API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/webhook/lead` | ingest an email JSON (`message_id` optional); if `WEBHOOK_SECRET` is set, requires `X-Webhook-Secret` header |
| GET | `/leads` | list leads + status (requires `X-API-Token` when `API_TOKEN` is set) |
| POST | `/leads/{id}/confirm` | `{"approve": true}` → synced, `false` → rejected (requires `X-API-Token` when `API_TOKEN` is set) |
| POST | `/dead-letters/{id}/replay` | re-run a failed payload (requires `X-API-Token` when `API_TOKEN` is set) |
| GET | `/docs` | OpenAPI UI |

Browser UI: `LLM_FAKE=1 streamlit run app/ui.py` — submit an email, work the review queue, browse leads and replay dead letters.

## 5. Quick start

```bash
git clone https://github.com/1ouxilisi/leadflow-ai-automation.git && cd leadflow-ai-automation
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# offline (no API key): deterministic extractor
LLM_FAKE=1 python scripts/evaluate.py --offline
LLM_FAKE=1 pytest -q

# run the service (set LLM_FAKE=1 for offline, or fill .env for a real LLM)
cp .env.example .env
uvicorn app.main:app --reload
curl -X POST localhost:8000/webhook/lead -H 'Content-Type: application/json' \
  -d '{"message_id":"m1","from":"a@b.com","subject":"咨询","body":"我们是昆明云杉科技有限公司，想采购知识库，预算 5 到 8 万，邮箱 zhang@yunshan.com"}'
```

## 6. Project structure

```
app/
  config.py     # env, paths, confidence threshold
  store.py      # SQLite: leads / dead_letters / events + JSONL/real webhook notify
  extractor.py  # Pydantic schema, real LLM + scripted fake extractor, retry
  pipeline.py   # process_email / confirm_lead / replay_dead_letter
  main.py       # FastAPI endpoints
  ui.py         # Streamlit UI: new email / review queue / all leads / dead letters
n8n/leadflow_workflow.json  # importable n8n front-door wrapper
eval/sample_emails.jsonl    # 10 test emails with expected routes
scripts/evaluate.py
tests/test_pipeline.py, tests/test_api.py, tests/test_notify.py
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

- Notification is always logged to `data/notifications.jsonl`; set `NOTIFY_WEBHOOK_URL` (+ `NOTIFY_WEBHOOK_FORMAT=lark|slack|generic`) to also POST to a real Lark/Slack webhook. Failed deliveries are logged and never break lead processing.
- The review queue is a single-user Streamlit page with no login / role control — not multi-user safe.
- Confidence is model-stated (not calibrated); a periodic sample audit is recommended.
- Webhook auth is an optional shared secret (`WEBHOOK_SECRET` + `X-Webhook-Secret` header, constant-time compared). If `WEBHOOK_SECRET` is left empty, the endpoint is open — set it before public deployment. `/leads`, `/confirm`, and `/dead-letters/{id}/replay` use a separate optional `API_TOKEN` (`X-API-Token` header); `/health` is always open.
- n8n workflow's HTTP node does not yet include the secret header; add it in n8n if you enable `WEBHOOK_SECRET`.

## License

MIT
