# Evaluation Results — LeadFlow

- Mode: offline fake extractor
- Emails: 30

| Metric | Value |
| --- | --- |
| Routing accuracy | 30/30 = 100% |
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
| msg-011 | auto | auto | PASS |
| msg-012 | auto | auto | PASS |
| msg-013 | auto | auto | PASS |
| msg-014 | auto | auto | PASS |
| msg-015 | auto | auto | PASS |
| msg-016 | auto | auto | PASS |
| msg-017 | auto | auto | PASS |
| msg-018 | auto | auto | PASS |
| msg-019 | auto | auto | PASS |
| msg-020 | auto | auto | PASS |
| msg-021 | needs_review | needs_review | PASS |
| msg-022 | needs_review | needs_review | PASS |
| msg-023 | needs_review | needs_review | PASS |
| msg-024 | needs_review | needs_review | PASS |
| msg-025 | needs_review | needs_review | PASS |
| msg-026 | needs_review | needs_review | PASS |
| msg-027 | dead_letter | dead_letter | PASS |
| msg-028 | dead_letter | dead_letter | PASS |
| msg-029 | dead_letter | dead_letter | PASS |
| msg-030 | dead_letter | dead_letter | PASS |
