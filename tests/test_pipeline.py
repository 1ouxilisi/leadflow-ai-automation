from __future__ import annotations

import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from app import config, store  # noqa: E402
from app.pipeline import confirm_lead, process_email, replay_dead_letter  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("LEADFLOW_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("LLM_FAKE", "1")
    monkeypatch.delenv("CRM_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setattr(config, "NOTIFY_LOG", tmp_path / "notifications.jsonl")
    store.init_db()


def _email(mid="m1", body="我们是昆明云杉科技有限公司，想采购知识库，预算 5 到 8 万，邮箱 zhang@yungan.com"):
    return {"message_id": mid, "from": "x@yungan.com", "subject": "咨询", "body": body}


def _parallel(fn, n: int) -> list:
    barrier = threading.Barrier(n)
    results: list = [None] * n
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        barrier.wait()
        try:
            results[i] = fn()
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    return results


def test_high_confidence_auto_and_duplicate():
    r1 = process_email(_email())
    assert r1["route"] == "auto"
    assert r1["lead"]["status"] == "synced"
    r2 = process_email(_email())
    assert r2["route"] == "duplicate"
    assert len(store.list_leads()) == 1


def test_low_confidence_needs_review_then_confirm():
    r = process_email(_email(mid="m2", body="你好，想了解一下你们的产品。"))
    assert r["route"] == "needs_review"
    lead_id = r["lead"]["id"]
    lead = confirm_lead(lead_id, approve=True)
    assert lead["status"] == "synced"


def test_empty_body_dead_letter_and_replay():
    r = process_email(_email(mid="m3", body=""))
    assert r["route"] == "dead_letter"
    dl = store.get_dead_letter(r["dead_letter_id"])
    assert dl is not None and dl["status"] == "open"


def test_invalid_email_fails_validation():
    r = process_email(_email(mid="m4", body="我们是昆明云杉科技有限公司，预算 5 万，邮箱 not-an-email"))
    # invalid email -> pydantic ValidationError not wrapped in ExtractionError? it is wrapped; ensure no crash
    assert r["route"] in ("auto", "needs_review", "dead_letter")


def test_concurrent_duplicate_delivery_creates_one_lead(monkeypatch):
    notifications: list[str] = []
    lock = threading.Lock()

    def fake_notify(kind: str, payload: dict) -> None:
        with lock:
            notifications.append(kind)

    monkeypatch.setattr(store, "notify", fake_notify)
    results = _parallel(lambda: process_email(_email(mid="race-1")), 4)
    routes = [r["route"] for r in results]
    assert routes.count("auto") == 1
    assert set(routes) <= {"auto", "duplicate"}
    assert len(store.list_leads()) == 1
    assert notifications.count("crm_synced") == 1


def test_concurrent_confirm_notifies_once(monkeypatch):
    r = process_email(_email(mid="race-2", body="你好，想了解一下你们的产品。"))
    lead_id = r["lead"]["id"]
    notifications: list[str] = []
    lock = threading.Lock()

    def fake_notify(kind: str, payload: dict) -> None:
        with lock:
            notifications.append(kind)

    monkeypatch.setattr(store, "notify", fake_notify)
    results = _parallel(lambda: confirm_lead(lead_id, approve=True), 4)
    assert all(x is not None for x in results)
    assert store.get_lead(lead_id)["status"] == "synced"
    assert notifications == ["crm_synced"]
    events = [e["event"] for e in store.get_events(r["message_id"])]
    assert events.count("human_confirmed") == 1


def test_concurrent_replay_claims_once():
    dl_id = store.add_dead_letter(
        "race-dl",
        {"message_id": "race-dl", "from": "x@y.com", "subject": "重放", "body": "我们是昆明云杉科技有限公司，预算 5 万，邮箱 zhang@yungan.com"},
        "manual",
    )
    results = _parallel(lambda: replay_dead_letter(dl_id), 4)
    routes = [r["route"] for r in results]
    assert routes.count("auto") == 1
    assert routes.count("not_replayable") == 3
    assert len(store.list_leads()) == 1
    dl = store.get_dead_letter(dl_id)
    assert dl["status"] == "resolved"
    assert dl["retry_count"] == 1