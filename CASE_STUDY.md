# Case study — LeadFlow: inbound lead email → validated JSON → CRM, with a human in the loop only where it matters

**One line:** A webhook receives a lead email, an LLM extracts a Pydantic-validated lead,
high-confidence leads sync straight to the CRM, low-confidence ones go to a review queue, failures
go to a replayable dead-letter queue — and duplicate deliveries never create duplicate leads.

| | |
| --- | --- |
| Repo | https://github.com/1ouxilisi/leadflow-ai-automation |
| Live demo (ModelScope) | https://modelscope.cn/studios/hongxin123/leadflow-demo |
| 3-min walkthrough | https://1ouxilisi.github.io/videos/leadflow.html |
| Stack | Python 3.12 · FastAPI · SQLite · Pydantic v2 · Streamlit · OpenAI-compatible LLM · n8n wrapper |
| Surfaces | `POST /webhook/lead` · `POST /leads/{id}/confirm` · `POST /dead-letters/{id}/replay` · Streamlit review UI |

## The problem

Sales inboxes are free text. The hard part is not calling an LLM — it is:

- not **losing** a lead when extraction fails,
- not **duplicating** a lead when the same email is delivered twice,
- not letting a bad extraction **silently enter the CRM**.

## What I built

- **Validated extraction** — `LeadExtraction` (company, contact, email, budget min/max, intent
  score, confidence) is checked by Pydantic before anything is written; invalid output or a missing
  key becomes a dead letter, never a half-written lead.
- **Confidence routing** — `confidence >= 0.7` → auto-synced; below → `needs_review` queue with
  approve/reject via API or the Streamlit UI.
- **Idempotency** — `message_id` (or a hash of from/subject/body) is UNIQUE in SQLite; a duplicate
  delivery returns `route: duplicate` with the existing lead and writes nothing.
- **Dead-letter queue + replay** — failures stored with payload + error, replayable through the API.
- **Audit + notifications** — every step lands in an `events` table; notifications go to JSONL
  and/or a Lark/Slack/generic webhook; CRM export failures are audited, not raised.
- **Ablation harness** — `scripts/ablation.py` compares the router against a keyword baseline and
  sweeps the confidence threshold on the same email set.

## Results

Email set: `eval/sample_emails.jsonl` — **30 emails** (15 auto, 10 needs_review, 5 dead_letter),
expanded from 10.

| Mode | Routing accuracy | Idempotency | Dead-letter replay |
| --- | --- | --- | --- |
| Offline deterministic extractor (30 emails) | 30/30 = 100% | PASS | PASS |
| Real LLM `DeepSeek-V4.1-Flash` (10-email run, 2026-12-16) | 10/10 = 100% | PASS | PASS |

**Router ablation** (`python scripts/ablation.py`, 30 emails, offline, deterministic):

| Router | Routing accuracy | Auto precision | Auto recall |
| --- | --- | --- | --- |
| Keyword-grep baseline (no extraction) | 25/30 = 83% | 78% | 93% |
| Always-auto baseline (no confidence gate) | 20/30 = 67% | 60% | 100% |
| **Field extraction + confidence gate (shipped, t = 0.70)** | **30/30 = 100%** | **100%** | **100%** |

**Confidence-threshold sensitivity** (same extractor, same emails):

| Threshold | Routing accuracy | Misrouted | Failure mode |
| --- | --- | --- | --- |
| 0.50 | 26/30 = 87% | 4 | incomplete leads → auto |
| **0.70 (shipped)** | **30/30 = 100%** | **0** | — |
| 0.85 | 25/30 = 83% | 5 | actionable leads → review |

The sweep is the useful part: `0.7` is not a magic number — it is the midpoint that fits this
extractor's confidence formula (0.95 − 0.20 per missing field). Push it up and good leads go to
manual review; push it down and incomplete leads enter the CRM. A client can re-run the same sweep
on their own emails before trusting the threshold.

A 240-item synthetic pilot additionally covers duplicates, rejected replays and throughput:
240/240 route matches, 20/20 dead letters replayed.

## How I'd run this on your inbox (fixed scope)

1. **Day 1–2** — sample 30–50 of your real lead emails, label the expected routes, run the sweep,
   agree the threshold.
2. **Day 3–5** — wire the webhook to your form/inbox (or the included n8n workflow), connect the
   CRM webhook, deploy the review UI.
3. **Day 6–7** — run the eval, hand over the runbook and the harness so you can re-check after any
   prompt or threshold change.

Typical fit: inbound enquiries from website forms / info@ inboxes for SMB sales teams that can't
afford a bad auto-import into the CRM.

**Commercials:** fixed price agreed on scope and acceptance before kick-off. Typical full delivery: USD 4k–11k / ¥30,000–80,000 (3–6 weeks); the one-week plan above is quoted as a fixed-scope pilot. Rates: https://1ouxilisi.github.io/services-en.html

## Limits

- Confidence is model-stated, not calibrated; no feedback loop from human decisions yet.
- SQLite single-node store; no multi-tenant isolation, PII retention policy or role-based UI auth.
- Real-LLM eval covers the original 10 emails; the 30-email run is offline only (deterministic
  extractor). Re-run `scripts/evaluate.py` with an API key after any prompt change.
- CRM export is a generic JSON webhook (via Zapier/Make or your endpoint), not a native OAuth
  connector.

## Contact

Hongxin Zhang — https://1ouxilisi.github.io/ · 1401360873@qq.com