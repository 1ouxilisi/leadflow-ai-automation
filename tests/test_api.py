from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app import config as app_config  # noqa: E402
from app.main import app, reset_rate_limiter  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_limiter():
    reset_rate_limiter()
    yield
    reset_rate_limiter()


def _env(monkeypatch, tmp_path, *, webhook="hook-secret", api="tok-123", rate=100):
    monkeypatch.setenv("LEADFLOW_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("LLM_FAKE", "1")
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", str(rate))
    monkeypatch.setattr(app_config, "NOTIFY_LOG", tmp_path / "notifications.jsonl")
    if webhook is None:
        monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    else:
        monkeypatch.setenv("WEBHOOK_SECRET", webhook)
    if api is None:
        monkeypatch.delenv("API_TOKEN", raising=False)
    else:
        monkeypatch.setenv("API_TOKEN", api)
    return TestClient(app)


def _payload(mid="api-1", body="你好，想了解一下你们的产品。"):
    return {"message_id": mid, "from": "a@b.com", "subject": "咨询", "body": body}


def test_secure_defaults_return_503_until_secrets_configured(monkeypatch, tmp_path):
    client = _env(monkeypatch, tmp_path, webhook=None, api=None)
    assert client.get("/health").json() == {"ok": True}
    r = client.post("/webhook/lead", json=_payload())
    assert r.status_code == 503
    assert client.get("/leads").status_code == 503


def test_webhook_and_confirm_flow(monkeypatch, tmp_path):
    client = _env(monkeypatch, tmp_path)
    hook = {"X-Webhook-Secret": "hook-secret"}
    auth = {"X-API-Token": "tok-123"}

    r = client.post("/webhook/lead", json=_payload(), headers=hook)
    assert r.status_code == 200
    data = r.json()
    assert data["route"] == "needs_review"
    lead_id = data["lead"]["id"]

    r = client.post(f"/leads/{lead_id}/confirm", json={"approve": True}, headers=auth)
    assert r.status_code == 200
    assert r.json()["status"] == "synced"
    assert client.get("/health").json() == {"ok": True}


def test_webhook_secret_guard(monkeypatch, tmp_path):
    client = _env(monkeypatch, tmp_path)
    payload = _payload("api-secret-1", "预算 5 万，联系 a@b.com")

    assert client.post("/webhook/lead", json=payload).status_code == 401
    assert client.post("/webhook/lead", json=payload, headers={"X-Webhook-Secret": "wrong"}).status_code == 401
    r = client.post("/webhook/lead", json=payload, headers={"X-Webhook-Secret": "hook-secret"})
    assert r.status_code == 200
    assert r.json()["route"] in {"auto", "needs_review"}


def test_api_token_guard(monkeypatch, tmp_path):
    client = _env(monkeypatch, tmp_path)
    hook = {"X-Webhook-Secret": "hook-secret"}
    auth = {"X-API-Token": "tok-123"}

    assert client.get("/leads").status_code == 401
    assert client.get("/leads", headers={"X-API-Token": "wrong"}).status_code == 401
    assert client.get("/leads", headers=auth).status_code == 200
    assert client.get("/health").status_code == 200

    payload = _payload("api-token-1", "预算 5 万，联系 a@b.com")
    r = client.post("/webhook/lead", json=payload, headers=hook)
    assert r.status_code == 200
    lead_id = r.json()["lead"]["id"]
    assert client.post(f"/leads/{lead_id}/confirm", json={"approve": True}).status_code == 401
    r = client.post(f"/leads/{lead_id}/confirm", json={"approve": True}, headers=auth)
    assert r.status_code == 200


def test_email_payload_uses_from_alias_and_validates_length(monkeypatch, tmp_path):
    client = _env(monkeypatch, tmp_path)
    hook = {"X-Webhook-Secret": "hook-secret"}
    payload = _payload("api-alias-1", "预算 5 万，联系 a@b.com")
    r = client.post("/webhook/lead", json=payload, headers=hook)
    assert r.status_code == 200
    lead = r.json()["lead"]
    assert '"from": "a@b.com"' in lead["raw_email"]

    too_long = _payload("api-long-1", "x" * 20001)
    assert client.post("/webhook/lead", json=too_long, headers=hook).status_code == 422


def test_leads_pagination(monkeypatch, tmp_path):
    client = _env(monkeypatch, tmp_path)
    hook = {"X-Webhook-Secret": "hook-secret"}
    auth = {"X-API-Token": "tok-123"}
    for i in range(3):
        assert client.post("/webhook/lead", json=_payload(f"page-{i}"), headers=hook).status_code == 200
    r = client.get("/leads?limit=1&offset=0", headers=auth)
    assert r.status_code == 200
    assert len(r.json()) == 1
    r2 = client.get("/leads?limit=10&offset=1", headers=auth)
    assert len(r2.json()) == 2
    assert client.get("/leads?limit=0", headers=auth).status_code == 422
    assert client.get("/leads?limit=201", headers=auth).status_code == 422


def test_replay_non_open_dead_letter_returns_409(monkeypatch, tmp_path):
    client = _env(monkeypatch, tmp_path)
    hook = {"X-Webhook-Secret": "hook-secret"}
    auth = {"X-API-Token": "tok-123"}
    r = client.post("/webhook/lead", json=_payload("dl-1", body=""), headers=hook)
    assert r.status_code == 200
    dl_id = r.json()["dead_letter_id"]
    r = client.post(f"/dead-letters/{dl_id}/replay", headers=auth)
    assert r.status_code == 200
    assert r.json()["route"] == "dead_letter"
    assert client.post(f"/dead-letters/{dl_id}/replay", headers=auth).status_code == 409
    assert client.post("/dead-letters/999999/replay", headers=auth).status_code == 404


def test_webhook_rate_limit(monkeypatch, tmp_path):
    client = _env(monkeypatch, tmp_path, rate=2)
    hook = {"X-Webhook-Secret": "hook-secret"}
    for i in range(2):
        assert client.post("/webhook/lead", json=_payload(f"rl-{i}"), headers=hook).status_code == 200
    r = client.post("/webhook/lead", json=_payload("rl-3"), headers=hook)
    assert r.status_code == 429
    assert r.headers.get("Retry-After")