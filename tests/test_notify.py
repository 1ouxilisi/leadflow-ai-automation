from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, store  # noqa: E402


class _FakeResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _read_log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_notify_logs_only_without_url(monkeypatch, tmp_path):
    log = tmp_path / "notifications.jsonl"
    monkeypatch.setattr(config, "NOTIFY_LOG", log)
    monkeypatch.delenv("NOTIFY_WEBHOOK_URL", raising=False)

    store.notify("review_needed", {"lead_id": "L-1"})
    rows = _read_log(log)
    assert rows[0]["kind"] == "review_needed"
    assert "delivery" not in rows[0]


def test_notify_posts_lark_webhook(monkeypatch, tmp_path):
    log = tmp_path / "notifications.jsonl"
    monkeypatch.setattr(config, "NOTIFY_LOG", log)
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "https://open.feishu.cn/open-apis/bot/v2/hook/test")
    monkeypatch.setenv("NOTIFY_WEBHOOK_FORMAT", "lark")

    captured = {}

    def fake_urlopen(req, timeout=0):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["timeout"] = timeout
        return _FakeResponse()

    monkeypatch.setattr(store.urllib.request, "urlopen", fake_urlopen)

    store.notify("crm_synced", {"lead_id": "L-2", "company": "云杉"})
    assert captured["url"].endswith("/hook/test")
    assert captured["body"]["msg_type"] == "text"
    assert "crm_synced" in captured["body"]["content"]["text"]
    assert "云杉" in captured["body"]["content"]["text"]

    row = _read_log(log)[0]
    assert row["delivery"] == {"format": "lark", "status": 200}


def test_notify_failure_is_non_fatal(monkeypatch, tmp_path):
    log = tmp_path / "notifications.jsonl"
    monkeypatch.setattr(config, "NOTIFY_LOG", log)
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "https://example.invalid/hook")
    monkeypatch.setenv("NOTIFY_WEBHOOK_FORMAT", "slack")

    def boom(req, timeout=0):
        raise OSError("network down")

    monkeypatch.setattr(store.urllib.request, "urlopen", boom)

    store.notify("review_needed", {"lead_id": "L-3"})
    row = _read_log(log)[0]
    assert row["delivery"]["format"] == "slack"
    assert "network down" in row["delivery"]["error"]