# Evaluation Results — LeadFlow

- Mode: real LLM
- Emails: 10

| Metric | Value |
| --- | --- |
| Routing accuracy | 10/10 = 100% |
| Idempotency (duplicate email → same lead) | PASS |
| Dead-letter replay | PASS |

| Message | Expected | Got | Result |
| --- | --- | --- | --- |
| msg-001 | auto | auto | PASS |
| msg-002 | auto | auto | PASS |
| msg-003 | needs_review | needs_review | PASS |
| msg-004 | needs_review | needs_review | PASS |
| msg-005 | auto | auto | PASS |
| msg-006 | needs_review | needs_review | PASS |
| msg-007 | dead_letter | dead_letter | PASS |
| msg-008 | auto | auto | PASS |
| msg-009 | needs_review | needs_review | PASS |
| msg-010 | auto | auto | PASS |
