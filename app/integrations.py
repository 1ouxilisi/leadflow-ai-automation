from __future__ import annotations

import json
import os
import smtplib
import urllib.request
from email.message import EmailMessage

_LEAD_EXPORT_FIELDS = (
    "id",
    "message_id",
    "company",
    "contact_name",
    "email",
    "need_summary",
    "budget_min",
    "budget_max",
    "intent_score",
    "confidence",
    "status",
    "created_at",
    "updated_at",
)


def send_email_notification(kind: str, payload: dict) -> dict | None:
    """Send a notification email when SMTP_HOST is configured; never raise.

    Env: SMTP_HOST, SMTP_PORT (587 default, 465 for SSL), SMTP_USER,
    SMTP_PASSWORD, SMTP_FROM, SMTP_TO (comma-separated), SMTP_USE_TLS=1,
    SMTP_USE_SSL=0, SMTP_TIMEOUT_S=5.
    Returns None when SMTP_HOST is unset, otherwise a delivery status dict.
    """
    host = os.getenv("SMTP_HOST", "").strip()
    if not host:
        return None
    recipients = [addr.strip() for addr in os.getenv("SMTP_TO", "").split(",") if addr.strip()]
    if not recipients:
        return {"channel": "smtp", "error": "SMTP_TO not configured"}
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    from_addr = os.getenv("SMTP_FROM", "").strip() or user
    if not from_addr:
        return {"channel": "smtp", "error": "SMTP_FROM or SMTP_USER not configured"}

    use_ssl = os.getenv("SMTP_USE_SSL", "0") == "1"
    port = int(os.getenv("SMTP_PORT", "465" if use_ssl else "587"))
    use_ssl = use_ssl or port == 465
    use_tls = os.getenv("SMTP_USE_TLS", "1") == "1"
    timeout = float(os.getenv("SMTP_TIMEOUT_S", "5"))

    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = f"[LeadFlow] {kind}"
    msg.set_content(json.dumps(payload, ensure_ascii=False, indent=2))

    client: smtplib.SMTP
    try:
        if use_ssl:
            client = smtplib.SMTP_SSL(host, port, timeout=timeout)
        else:
            client = smtplib.SMTP(host, port, timeout=timeout)
        try:
            if not use_ssl and use_tls:
                client.starttls()
            if user:
                client.login(user, password)
            client.send_message(msg)
        finally:
            try:
                client.quit()
            except Exception:  # noqa: BLE001 - best-effort close
                pass
        return {"channel": "smtp", "status": 200, "recipients": len(recipients)}
    except Exception as exc:  # noqa: BLE001 - notification failure is non-fatal
        return {"channel": "smtp", "error": str(exc)[:200]}


def sync_crm(lead: dict) -> dict | None:
    """POST a synced lead to an external CRM/webhook when CRM_WEBHOOK_URL is set.

    This is a generic JSON webhook (works with Zapier/Make/HubSpot-style relay),
    not a vendor-specific OAuth CRM connector. Returns None when unconfigured;
    never raises. Sends only structured lead fields, not the raw email body.
    """
    url = os.getenv("CRM_WEBHOOK_URL", "").strip()
    if not url:
        return None
    token = os.getenv("CRM_WEBHOOK_TOKEN", "").strip()
    timeout = float(os.getenv("CRM_WEBHOOK_TIMEOUT_S", "5"))
    lead_payload = {field: lead.get(field) for field in _LEAD_EXPORT_FIELDS}
    body = json.dumps(
        {"event": "lead.synced", "lead": lead_payload},
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Content-Type": "application/json", "X-LeadFlow-Event": "lead.synced"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {"channel": "crm_webhook", "status": int(getattr(resp, "status", 200))}
    except Exception as exc:  # noqa: BLE001 - export failure is non-fatal
        return {"channel": "crm_webhook", "error": str(exc)[:200]}