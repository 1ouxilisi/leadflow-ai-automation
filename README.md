# LeadFlow — AI Lead Automation (Email → LLM extraction → Human review → CRM)

[![tests](https://github.com/1ouxilisi/leadflow-ai-automation/actions/workflows/tests.yml/badge.svg)](https://github.com/1ouxilisi/leadflow-ai-automation/actions/workflows/tests.yml)
[![Demo](https://img.shields.io/badge/Demo-live-brightgreen)](https://modelscope.cn/studios/hongxin123/leadflow-demo)
[![Video](https://img.shields.io/badge/Video-3%20min-blue)](https://1ouxilisi.github.io/videos/leadflow.html)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB)](https://www.python.org/)

> **Four-project LLM series:** [Spruce RAG](https://github.com/1ouxilisi/spruce-rag-qa) · [TaskPilot](https://github.com/1ouxilisi/taskpilot-langgraph-agent) · LeadFlow (this repo) · [FramePilot](https://github.com/1ouxilisi/framepilot-vision-agent) — case studies PDF: [case-studies-en.pdf](https://1ouxilisi.github.io/case-studies-en.pdf)

Inbound lead email hits a webhook → LLM extracts a validated JSON lead → high-confidence leads auto-sync to CRM, low-confidence go to human review, failures go to a dead-letter queue; duplicate emails never create duplicate leads.

- **Live demo:** [ModelScope](https://modelscope.cn/studios/hongxin123/leadflow-demo) · **walkthrough:** [video](https://1ouxilisi.github.io/videos/leadflow.html)
- **Evidence:** [`10-email real-LLM run`](results/eval_results.md) · [`30-email offline run`](results/eval_results_offline_30q.md) · [`router ablation`](results/ablation.md) · [`synthetic pilot`](results/synthetic_pilot_report.md) · [`CASE_STUDY.md`](CASE_STUDY.md)

![LeadFlow Streamlit UI](docs/ui.png)

---

## Numbers first

| Check | Result |
|---|---|
| 30-email offline run | routing **30/30**, idempotency PASS, dead-letter replay PASS |
| Real-LLM run (`DeepSeek-V4.1-Flash`) | **10/10** on original 10 emails; idempotency + replay PASS |
| Router ablation (30 emails) | keyword-grep baseline 25/30 (83%, auto precision 78%) · always-auto 20/30 (67%) · **shipped confidence gate 30/30 (100%)** |
| Threshold sweep | 0.50 → 26/30 · **0.70 shipped → 30/30** · 0.85 → 25/30 |
| 200-email synthetic pilot | **240/240** expected routes, **40/40** duplicates suppressed, **20/20** dead letters replayed, 213/213 leads |
| Tests / CI | **22 tests** + Ruff + offline eval + Docker build |

**Important boundary:** the 30-email set is self-authored and has an offline run only; real-LLM numbers cover the original 10 emails. Confidence is model-stated and not calibrated; CI does not re-run the real-LLM eval.

---

## How it works

- **Validated extraction:** Pydantic `LeadExtraction` (company, contact, email, budget min/max, intent score, confidence); invalid JSON / missing API → dead letter, never half-written lead.
- **Confidence routing:** `confidence >= 0.7` → `synced`; else `needs_review`, human calls `POST /leads/{id}/confirm` approve/reject.
- **Idempotency:** `message_id` (or hash of from/subject/body) UNIQUE in SQLite; duplicate delivery returns `duplicate` and writes nothing.
- **Dead-letter queue + replay:** failed emails stored with payload + error; `POST /dead-letters/{id}/replay` atomically claims and retries.
- **Events + delivery:** every step in `events` table; notifications logged to JSONL, optionally webhook (Lark/Slack) or SMTP; optional CRM JSON webhook export.
- **n8n wrapper:** [`n8n/leadflow_workflow.json`](n8n/leadflow_workflow.json) (Webhook → HTTP Request → IF needs_review → Feishu notify).

---

## Quick start

```bash
git clone https://github.com/1ouxilisi/leadflow-ai-automation.git && cd leadflow-ai-automation
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

LLM_FAKE=1 python scripts/evaluate.py --offline   # offline, no API key
pip install -r requirements-dev.txt && LLM_FAKE=1 pytest -q

cp .env.example .env
export WEBHOOK_SECRET=change-me-webhook-secret API_TOKEN=change-me-api-token
LLM_FAKE=1 uvicorn app.main:app --reload
curl -X POST localhost:8000/webhook/lead -H 'Content-Type: application/json' \
  -H "X-Webhook-Secret: $WEBHOOK_SECRET" \
  -d '{"message_id":"m1","from":"a@b.com","subject":"咨询","body":"我们是昆明云杉科技有限公司，想采购知识库，预算 5 到 8 万，邮箱 zhang@yunshan.com"}'
curl localhost:8000/leads -H "X-API-Token: $API_TOKEN"

LLM_FAKE=1 streamlit run app/ui.py               # review queue / dead letters UI
```

All `/webhook/lead` calls require `X-Webhook-Secret` (`503` if unset, `401` if wrong); `/leads`, `/confirm`, `/replay` require `X-API-Token`. Body limits: `from` ≤320, `subject` ≤500, `body` ≤20,000 chars, JSON ≤128 KB; webhook rate limit 60 req/min/IP; LLM timeout 30 s + 1 retry. OpenAPI: `/docs`.

---

## Scope & links

- **Stack:** Python 3.12, FastAPI, Pydantic, SQLite (WAL + atomic transitions), Streamlit, OpenAI-compatible LLM.
- **Not included yet:** vendor-native CRM OAuth, calibrated confidence / feedback loop, multi-tenant isolation, PII retention policy, background retry worker, login/roles on Streamlit UI.
- **Deployment:** `Dockerfile` / `docker compose up --build` (API `:8000`, UI `:8501`, shared SQLite volume).
- **Design notes:** [`CASE_STUDY.md`](CASE_STUDY.md) · [`results/`](results/).

MIT © 2026 Hongxin Zhang.
