from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.request
from pathlib import Path

from app import config


def _conn() -> sqlite3.Connection:
    path = config.db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = _conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS leads (
            id TEXT PRIMARY KEY,
            message_id TEXT UNIQUE NOT NULL,
            company TEXT,
            contact_name TEXT,
            email TEXT,
            need_summary TEXT,
            budget_min REAL,
            budget_max REAL,
            intent_score INTEGER,
            confidence REAL,
            status TEXT NOT NULL,
            raw_email TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS dead_letters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id TEXT,
            payload TEXT,
            error TEXT,
            status TEXT DEFAULT 'open',
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id TEXT,
            event TEXT,
            detail TEXT,
            created_at TEXT
        );
        """
    )
    conn.commit()
    conn.close()


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def message_key(payload: dict) -> str:
    if payload.get("message_id"):
        return str(payload["message_id"])
    raw = f"{payload.get('from', '')}|{payload.get('subject', '')}|{payload.get('body', '')}"
    return "h-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def get_lead_by_message(message_id: str) -> dict | None:
    conn = _conn()
    row = conn.execute("SELECT * FROM leads WHERE message_id = ?", (message_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_lead(lead_id: str) -> dict | None:
    conn = _conn()
    row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_lead(message_id: str, data: dict, status: str, raw_email: dict) -> dict:
    conn = _conn()
    lead_id = "L-" + hashlib.sha1(message_id.encode("utf-8")).hexdigest()[:8]
    ts = now()
    conn.execute(
        """INSERT INTO leads (id, message_id, company, contact_name, email, need_summary,
           budget_min, budget_max, intent_score, confidence, status, raw_email, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            lead_id,
            message_id,
            data.get("company", ""),
            data.get("contact_name", ""),
            data.get("email", ""),
            data.get("need_summary", ""),
            data.get("budget_min"),
            data.get("budget_max"),
            data.get("intent_score"),
            data.get("confidence"),
            status,
            json.dumps(raw_email, ensure_ascii=False),
            ts,
            ts,
        ),
    )
    conn.commit()
    conn.close()
    return get_lead(lead_id)  # type: ignore[return-value]


def update_lead_status(lead_id: str, status: str) -> dict | None:
    conn = _conn()
    conn.execute("UPDATE leads SET status = ?, updated_at = ? WHERE id = ?", (status, now(), lead_id))
    conn.commit()
    conn.close()
    return get_lead(lead_id)


def add_dead_letter(message_id: str, payload: dict, error: str) -> int:
    conn = _conn()
    cur = conn.execute(
        "INSERT INTO dead_letters (message_id, payload, error, created_at) VALUES (?,?,?,?)",
        (message_id, json.dumps(payload, ensure_ascii=False), error, now()),
    )
    conn.commit()
    conn.close()
    return int(cur.lastrowid)


def get_dead_letter(dl_id: int) -> dict | None:
    conn = _conn()
    row = conn.execute("SELECT * FROM dead_letters WHERE id = ?", (dl_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def resolve_dead_letter(dl_id: int) -> None:
    conn = _conn()
    conn.execute("UPDATE dead_letters SET status = 'resolved' WHERE id = ?", (dl_id,))
    conn.commit()
    conn.close()


def add_event(message_id: str, event: str, detail: str = "") -> None:
    conn = _conn()
    conn.execute(
        "INSERT INTO events (message_id, event, detail, created_at) VALUES (?,?,?,?)",
        (message_id, event, detail, now()),
    )
    conn.commit()
    conn.close()


def get_events(message_id: str) -> list[dict]:
    conn = _conn()
    rows = conn.execute("SELECT * FROM events WHERE message_id = ? ORDER BY id", (message_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_leads() -> list[dict]:
    conn = _conn()
    rows = conn.execute("SELECT * FROM leads ORDER BY created_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_dead_letters() -> list[dict]:
    conn = _conn()
    rows = conn.execute("SELECT * FROM dead_letters ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _post_webhook(kind: str, payload: dict) -> dict | None:
    """Optionally POST the notification to a real Lark/Slack/generic webhook.

    Controlled by NOTIFY_WEBHOOK_URL and NOTIFY_WEBHOOK_FORMAT (lark | slack | generic).
    Returns a delivery dict when a request was attempted; None when no URL is configured.
    Never raises — a failed notification must not break lead processing.
    """
    url = os.getenv("NOTIFY_WEBHOOK_URL", "").strip()
    if not url:
        return None
    fmt = os.getenv("NOTIFY_WEBHOOK_FORMAT", "lark").strip().lower()
    text = f"[LeadFlow] {kind}: {json.dumps(payload, ensure_ascii=False)}"
    if fmt == "lark":
        body = {"msg_type": "text", "content": {"text": text}}
    elif fmt == "slack":
        body = {"text": text}
    else:
        body = {"kind": kind, "text": text, "payload": payload}
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return {"format": fmt, "status": int(getattr(resp, "status", 200))}
    except Exception as exc:  # noqa: BLE001 - notification failure is non-fatal
        return {"format": fmt, "error": str(exc)[:200]}


def notify(kind: str, payload: dict) -> None:
    """Log every notification to JSONL, and optionally deliver to a real webhook."""
    path = config.NOTIFY_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"kind": kind, **payload, "at": now()}
    delivery = _post_webhook(kind, payload)
    if delivery is not None:
        record["delivery"] = delivery
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")