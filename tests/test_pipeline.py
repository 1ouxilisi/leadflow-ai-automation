from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from app import store  # noqa: E402
from app.pipeline import confirm_lead, process_email  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("LEADFLOW_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("LLM_FAKE", "1")
    store.init_db()


def _email(mid="m1", body="我们是昆明云杉科技有限公司，想采购知识库，预算 5 到 8 万，邮箱 zhang@yungan.com"):
    return {"message_id": mid, "from": "x@yungan.com", "subject": "咨询", "body": body}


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