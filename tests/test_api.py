from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def test_webhook_and_confirm_flow(monkeypatch, tmp_path):
    monkeypatch.setenv("LEADFLOW_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("LLM_FAKE", "1")
    client = TestClient(app)

    payload = {
        "message_id": "api-1",
        "from": "a@b.com",
        "subject": "咨询",
        "body": "你好，想了解一下你们的产品。",
    }
    r = client.post("/webhook/lead", json=payload)
    assert r.status_code == 200
    data = r.json()
    assert data["route"] == "needs_review"
    lead_id = data["lead"]["id"]

    r = client.post(f"/leads/{lead_id}/confirm", json={"approve": True})
    assert r.status_code == 200
    assert r.json()["status"] == "synced"

    assert client.get("/health").json() == {"ok": True}


def test_webhook_secret_guard(monkeypatch, tmp_path):
    monkeypatch.setenv("LEADFLOW_DB", str(tmp_path / "api-secret.db"))
    monkeypatch.setenv("LLM_FAKE", "1")
    monkeypatch.setenv("WEBHOOK_SECRET", "s3cret")
    client = TestClient(app)

    payload = {"message_id": "api-secret-1", "from": "a@b.com", "subject": "咨询", "body": "预算 5 万，联系 a@b.com"}
    assert client.post("/webhook/lead", json=payload).status_code == 401
    assert client.post("/webhook/lead", json=payload, headers={"X-Webhook-Secret": "wrong"}).status_code == 401
    r = client.post("/webhook/lead", json=payload, headers={"X-Webhook-Secret": "s3cret"})
    assert r.status_code == 200
    assert r.json()["route"] in {"auto", "needs_review"}


def test_api_token_guard(monkeypatch, tmp_path):
    monkeypatch.setenv("LEADFLOW_DB", str(tmp_path / "api-token.db"))
    monkeypatch.setenv("LLM_FAKE", "1")
    monkeypatch.setenv("API_TOKEN", "tok-123")
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    client = TestClient(app)

    assert client.get("/leads").status_code == 401
    assert client.get("/leads", headers={"X-API-Token": "wrong"}).status_code == 401
    assert client.get("/leads", headers={"X-API-Token": "tok-123"}).status_code == 200
    assert client.get("/health").status_code == 200

    payload = {"message_id": "api-token-1", "from": "a@b.com", "subject": "咨询", "body": "预算 5 万，联系 a@b.com"}
    r = client.post("/webhook/lead", json=payload)  # webhook guard is separate (WEBHOOK_SECRET unset)
    assert r.status_code == 200
    lead_id = r.json()["lead"]["id"]
    assert client.post(f"/leads/{lead_id}/confirm", json={"approve": True}).status_code == 401
    r = client.post(
        f"/leads/{lead_id}/confirm",
        json={"approve": True},
        headers={"X-API-Token": "tok-123"},
    )
    assert r.status_code == 200