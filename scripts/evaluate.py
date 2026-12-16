"""Offline evaluation of the lead pipeline (no API key needed).

Usage: python scripts/evaluate.py --offline
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true", help="use deterministic fake extractor")
    args = parser.parse_args()
    if args.offline:
        os.environ["LLM_FAKE"] = "1"

    tmp = tempfile.mkdtemp(prefix="leadflow-eval-")
    os.environ["LEADFLOW_DB"] = str(Path(tmp) / "eval.db")

    from app import store
    from app.pipeline import process_email, replay_dead_letter

    emails = [
        json.loads(line)
        for line in (ROOT / "eval" / "sample_emails.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    store.init_db()

    rows = []
    correct = 0
    for e in emails:
        res = process_email({k: e[k] for k in ("message_id", "from", "subject", "body")})
        route = res["route"]
        ok = route == e["expect_route"]
        correct += int(ok)
        rows.append((e["message_id"], e["expect_route"], route, "PASS" if ok else "FAIL"))

    total = len(emails)
    # idempotency: processing msg-001 again must return duplicate and not create a second lead
    dup = process_email({k: emails[0][k] for k in ("message_id", "from", "subject", "body")})
    leads_count = len(store.list_leads())
    expected_leads = sum(1 for e in emails if e["expect_route"] in ("auto", "needs_review"))
    idem_ok = dup["route"] == "duplicate" and leads_count == expected_leads

    # replay: reprocessing the dead-letter payload still goes dead (empty body), but replay endpoint must work
    dead_rows = [r for r in rows if r[3] == "PASS" and r[2] == "dead_letter"]
    replay_ok = False
    if dead_rows:
        dl = store.add_dead_letter(
            "msg-007",
            {
                "message_id": "msg-001-replay",
                "from": "zhang.wei@yungan.com",
                "subject": "重放：采购咨询智能知识库",
                "body": "我们是昆明云杉科技有限公司，想采购你们的智能知识库产品，预算 5 到 8 万，联系人：张伟，邮箱 zhang.wei@yungan.com，希望下周安排演示。",
            },
            "manual",
        )
        out = replay_dead_letter(dl)
        replay_ok = bool(out and out["route"] == "auto")

    lines = [
        "# Evaluation Results — LeadFlow",
        "",
        f"- Mode: {'offline fake extractor' if args.offline else 'real LLM'}",
        f"- Emails: {total}",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Routing accuracy | {correct}/{total} = {correct / total:.0%} |",
        f"| Idempotency (duplicate email → same lead) | {'PASS' if idem_ok else 'FAIL'} |",
        f"| Dead-letter replay | {'PASS' if replay_ok else 'FAIL'} |",
        "",
        "| Message | Expected | Got | Result |",
        "| --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append("| " + " | ".join(r) + " |")
    text = "\n".join(lines) + "\n"
    out_path = ROOT / "results" / "eval_results.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()