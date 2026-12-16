from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, integrations, store  # noqa: E402
from app.pipeline import process_email  # noqa: E402


class FakeSMTP:
    instances: list[FakeSMTP] = []

    def __init__(self, host, port, timeout):
        self.host, self.port, self.timeout = host, port, timeout
        self.started_tls = False
        self.logged_in = None
        self.sent = []
        self.quit_called = False
        FakeSMTP.instances.append(self)

    def starttls(self):
        self.started_tls = True

    def login(self, user, password):
        self.logged_in = (user, password)

    def send_message(self, msg):
        self.sent.append(msg)

    def quit(self):
        self.quit_called = True


def test_email_notification_sends_via_smtp(monkeypatch):
    FakeSMTP.instances.clear()
    monkeypatch.setattr(integrations.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "bot@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("SMTP_FROM", "bot@example.com")
    monkeypatch.setenv("SMTP_TO", "sales@example.com,ops@example.com")
    monkeypatch.setenv("SMTP_USE_TLS", "1")

    res = integrations.send_email_notification("review_needed", {"lead_id": "L-1"})

    assert res == {"channel": "smtp", "status": 200, "recipients": 2}
    client = FakeSMTP.instances[0]
    assert client.host == "smtp.example.com" and client.port == 587
    assert client.started_tls and client.logged_in == ("bot@example.com", "secret")
    msg = client.sent[0]
    assert msg["To"] == "sales@example.com, ops@example.com"
    assert msg["Subject"] == "[LeadFlow] review_needed"
    assert "L-1" in msg.get_content()


def test_email_notification_requires_recipient(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "bot@example.com")
    monkeypatch.delenv("SMTP_TO", raising=False)

    res = integrations.send_email_notification("review_needed", {"lead_id": "L-1"})

    assert res == {"channel": "smtp", "error": "SMTP_TO not configured"}


def test_sync_crm_posts_structured_lead(monkeypatch):
    captured = {}

    class _Resp:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout):
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr(integrations.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("CRM_WEBHOOK_URL", "https://crm.example.com/hooks/leadflow")
    monkeypatch.setenv("CRM_WEBHOOK_TOKEN", "crm-token")
    lead = {
        "id": "L-1",
        "message_id": "m1",
        "company": "Yungan",
        "email": "lead@example.com",
        "status": "synced",
        "raw_email": "private body should not leave LeadFlow",
    }

    res = integrations.sync_crm(lead)

    assert res == {"channel": "crm_webhook", "status": 201}
    assert captured["url"] == "https://crm.example.com/hooks/leadflow"
    assert captured["headers"]["Authorization"] == "Bearer crm-token"
    assert captured["body"]["event"] == "lead.synced"
    assert captured["body"]["lead"]["company"] == "Yungan"
    assert "raw_email" not in captured["body"]["lead"]


def test_pipeline_records_crm_export_and_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("LEADFLOW_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("LLM_FAKE", "1")
    monkeypatch.setattr(config, "NOTIFY_LOG", tmp_path / "notifications.jsonl")
    store.init_db()

    def ok(lead):
        return {"channel": "crm_webhook", "status": 200}

    monkeypatch.setattr(integrations, "sync_crm", ok)
    res = process_email(
        {
            "message_id": "crm-ok",
            "from": "x@yungan.com",
            "subject": "咨询",
            "body": "我们是昆明云杉科技有限公司，想采购知识库，预算 5 到 8 万，邮箱 zhang@yungan.com",
        }
    )
    assert res["route"] == "auto"
    events = [e["event"] for e in store.get_events("crm-ok")]
    assert "crm_exported" in events

    def fail(lead):
        return {"channel": "crm_webhook", "error": "connection refused"}

    monkeypatch.setattr(integrations, "sync_crm", fail)
    res = process_email(
        {
            "message_id": "crm-fail",
            "from": "x@yungan.com",
            "subject": "咨询",
            "body": "我们是昆明云杉科技有限公司，想采购知识库，预算 5 到 8 万，邮箱 zhang@yungan.com",
        }
    )
    assert res["route"] == "auto"
    events = [e["event"] for e in store.get_events("crm-fail")]
    assert "crm_export_failed" in events
    rows = [
        json.loads(line)
        for line in (tmp_path / "notifications.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert any(row["kind"] == "crm_export_failed" for row in rows)