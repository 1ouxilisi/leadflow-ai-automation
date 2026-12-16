"""Run a deterministic, synthetic pilot for LeadFlow (no real users, no API key).

The pilot creates synthetic inbound emails, replays duplicates, verifies dead-letter
recovery, and measures local pipeline throughput. It is an offline engineering
stress/regression check — not evidence of real-world traffic or LLM quality.

Usage:
    LLM_FAKE=1 python scripts/synthetic_pilot.py --unique 200 --duplicates 40 --recoveries 20
"""
from __future__ import annotations

import argparse
import os
import random
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


COMPANY_PREFIXES = [
    "昆明云杉",
    "曲靖星河",
    "大理苍山",
    "保山恒信",
    "芒市晨光",
    "瑞丽跨境",
    "成都锦程",
    "杭州青禾",
    "深圳前海",
    "上海澄明",
    "北京北辰",
    "广州南风",
]
COMPANY_SUFFIXES = ["科技有限公司", "教育", "物流", "制造", "工作室", "集团"]
CONTACTS = ["张伟", "李娜", "王强", "陈静", "赵敏", "周涛", "杨洋", "刘芳", "何磊", "徐婷"]
NEEDS = ["AI 知识库", "客服自动化", "数据分析平台", "销售线索系统", "内部 Agent 编排"]
SUBJECTS = ["采购咨询：AI 知识库", "合作咨询", "产品演示预约", "报价请求"]
EMAIL_DOMAINS = ["example.com", "demo-mail.cn", "sample.org"]


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100) * (len(ordered) - 1)))))
    return ordered[idx]


def _build_unique_payloads(count: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    payloads: list[dict] = []
    for i in range(count):
        roll = rng.random()
        if roll < 0.70:
            category = "complete"
        elif roll < 0.85:
            category = "one_missing"
        elif roll < 0.95:
            category = "low_confidence"
        else:
            category = "invalid"

        prefix = rng.choice(COMPANY_PREFIXES)
        company = f"{prefix}{rng.choice(COMPANY_SUFFIXES)}"
        contact = rng.choice(CONTACTS)
        email = f"lead{i:04d}@{rng.choice(EMAIL_DOMAINS)}"
        need = rng.choice(NEEDS)
        subject = rng.choice(SUBJECTS)
        message_id = f"syn-{i:04d}"

        if category == "complete":
            lo = rng.randint(2, 10)
            hi = lo + rng.randint(2, 10)
            body = (
                f"你好，我们是{company}，想采购{need}，预算 {lo} 到 {hi} 万，"
                f"联系人：{contact}，邮箱：{email}。希望下周安排演示。"
            )
            expect = "auto"
        elif category == "one_missing":
            body = f"你好，我们是{company}，想了解{need}，联系人：{contact}，邮箱：{email}。希望安排演示。"
            expect = "auto"
        elif category == "low_confidence":
            body = f"你好，我们是{company}，想了解{need}产品，请联系我们。"
            expect = "needs_review"
        else:
            subject = "咨询"
            body = "" if i % 2 == 0 else "好的"
            expect = "dead_letter"

        payloads.append(
            {
                "message_id": message_id,
                "from": email,
                "subject": subject,
                "body": body,
                "category": category,
                "expect_route": expect,
            }
        )
    return payloads


def _public_payload(payload: dict) -> dict:
    return {k: payload[k] for k in ("message_id", "from", "subject", "body")}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--unique", type=int, default=200, help="number of unique synthetic emails")
    parser.add_argument("--duplicates", type=int, default=40, help="duplicate deliveries to inject")
    parser.add_argument("--recoveries", type=int, default=20, help="valid dead letters to replay")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    os.environ["LLM_FAKE"] = "1"
    for key in ("NOTIFY_WEBHOOK_URL", "CRM_WEBHOOK_URL", "SMTP_HOST", "SMTP_TO"):
        os.environ.pop(key, None)

    tmp = Path(tempfile.mkdtemp(prefix="leadflow-synthetic-pilot-"))
    os.environ["LEADFLOW_DB"] = str(tmp / "pilot.db")

    from app import config, store
    from app.pipeline import process_email, replay_dead_letter

    config.NOTIFY_LOG = tmp / "notifications.jsonl"
    store.init_db()

    unique = _build_unique_payloads(args.unique, args.seed)
    rng = random.Random(args.seed + 1)
    valid_for_duplication = [p for p in unique if p["expect_route"] in ("auto", "needs_review")]
    duplicate_targets = [rng.choice(valid_for_duplication) for _ in range(args.duplicates)]

    deliveries: list[tuple[dict, str | None]] = [(_public_payload(p), p["expect_route"]) for p in unique]
    deliveries.extend((_public_payload(p), "duplicate") for p in duplicate_targets)

    route_counts: dict[str, int] = {}
    correct = 0
    latencies_ms: list[float] = []
    start = time.perf_counter()
    for payload, expected in deliveries:
        t0 = time.perf_counter()
        result = process_email(payload)
        latencies_ms.append((time.perf_counter() - t0) * 1000)
        route = result["route"]
        route_counts[route] = route_counts.get(route, 0) + 1
        if expected is None:
            continue
        if route == expected:
            correct += 1
        else:
            print(f"ROUTE MISMATCH {payload.get('message_id')}: expected={expected} got={route}")

    # Simulate valid messages that had been parked in the dead-letter queue and were replayed.
    recovery_ok = 0
    for i in range(args.recoveries):
        payload = {
            "message_id": f"rec-{i:04d}",
            "from": f"recovered{i:04d}@example.com",
            "subject": "重放：采购咨询",
            "body": "我们是昆明云杉科技有限公司，想采购知识库，预算 5 到 8 万，联系人：张伟，邮箱：zhang@example.com，希望安排演示。",
        }
        dl_id = store.add_dead_letter(payload["message_id"], payload, "simulated transient failure")
        result = replay_dead_letter(dl_id)
        dl = store.get_dead_letter(dl_id)
        if result and result.get("route") == "auto" and dl and dl.get("status") == "resolved":
            recovery_ok += 1

    elapsed = time.perf_counter() - start
    leads = store.list_leads(limit=10000)
    dead_letters = store.list_dead_letters()
    expected_leads = sum(1 for p in unique if p["expect_route"] in ("auto", "needs_review")) + args.recoveries
    expected_open_dl = sum(1 for p in unique if p["expect_route"] == "dead_letter")
    open_dl = sum(1 for d in dead_letters if d["status"] == "open")

    total_deliveries = len(deliveries)
    expected_duplicate_routes = sum(1 for _, expected in deliveries if expected == "duplicate")
    duplicate_routes = route_counts.get("duplicate", 0)
    route_accuracy = correct / total_deliveries
    invariants_ok = len(leads) == expected_leads and open_dl == expected_open_dl
    total_elapsed_ms = elapsed * 1000

    report = [
        "# Synthetic Pilot — LeadFlow",
        "",
        "> **Scope:** deterministic synthetic data only. No real users, customers, emails, or production traffic. "
        "This is an offline reliability/regression check, not proof of market demand or real-world accuracy.",
        "",
        "## Workload",
        "",
        "| Item | Count |",
        "| --- | --- |",
        f"| Unique synthetic emails | {args.unique} |",
        f"| Duplicate deliveries injected | {args.duplicates} |",
        f"| Valid dead letters replayed | {args.recoveries} |",
        f"| Total deliveries processed | {total_deliveries} |",
        "",
        "## Results",
        "",
        "| Metric | Result |",
        "| --- | --- |",
        f"| Expected route matches | {correct}/{total_deliveries} = {route_accuracy:.1%} |",
        f"| Duplicate deliveries suppressed | {duplicate_routes}/{expected_duplicate_routes} |",
        f"| Dead-letter replays resolved and ingested | {recovery_ok}/{args.recoveries} |",
        f"| Leads stored | {len(leads)} (expected {expected_leads}) |",
        f"| Open dead letters | {open_dl} (expected {expected_open_dl}) |",
        f"| Duplicate/idempotency invariant | {'PASS' if invariants_ok else 'FAIL'} |",
        f"| In-process throughput | {total_deliveries / elapsed:.1f} deliveries/sec |",
        f"| Per-delivery latency p50 / p95 | {median(latencies_ms):.2f} ms / {_percentile(latencies_ms, 95):.2f} ms |",
        f"| Total elapsed | {total_elapsed_ms:.1f} ms |",
        "",
        "## Route breakdown",
        "",
        "| Route | Count |",
        "| --- | --- |",
    ]
    for route, count in sorted(route_counts.items()):
        report.append(f"| {route} | {count} |")
    report.extend(
        [
            "",
            "## Boundaries",
            "",
            "- Uses the deterministic offline extractor (`LLM_FAKE=1`), so latency and cost do not represent a real LLM.",
            "- Runs in-process against a temporary SQLite database; this is not an HTTP, multi-user, or network load test.",
            "- Synthetic scenarios are self-authored and cannot replace external users, paid pilots, or human review.",
            "- The purpose is to show reproducible failure handling and state invariants under a larger simulated workload.",
            "",
            "Run:",
            "",
            "```bash",
            "LLM_FAKE=1 python scripts/synthetic_pilot.py --unique 200 --duplicates 40 --recoveries 20",
            "```",
            "",
        ]
    )
    out_path = ROOT / "results" / "synthetic_pilot_report.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    main()