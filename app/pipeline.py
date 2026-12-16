from __future__ import annotations

import json
import sqlite3

from app import config, integrations, store
from app.extractor import ExtractionError, extract_lead


def _create_lead_or_duplicate(
    message_id: str, data: dict, status: str, payload: dict
) -> tuple[dict | None, dict | None]:
    """Insert a new lead; if a concurrent delivery won the UNIQUE(message_id) race, return it."""
    try:
        return store.create_lead(message_id, data, status, payload), None
    except sqlite3.IntegrityError:
        existing = store.get_lead_by_message(message_id)
        if existing is not None:
            return None, existing
        raise


def _export_to_crm(lead: dict) -> None:
    """Best-effort external CRM webhook export; failures are audited, not raised."""
    result = integrations.sync_crm(lead)
    if result is None:
        return
    if "error" in result:
        store.add_event(lead["message_id"], "crm_export_failed", result["error"])
        store.notify("crm_export_failed", {"lead_id": lead["id"], "error": result["error"]})
    else:
        store.add_event(lead["message_id"], "crm_exported", f"status={result.get('status')}")


def process_email(payload: dict) -> dict:
    """Idempotent lead pipeline: extract -> route -> (auto) CRM+notify | (low confidence) review | (error) dead letter."""
    store.init_db()
    message_id = store.message_key(payload)

    existing = store.get_lead_by_message(message_id)
    if existing:
        return {"route": "duplicate", "message_id": message_id, "lead": existing}

    store.add_event(message_id, "received")

    if not payload.get("body") or not str(payload.get("body")).strip():
        dl_id = store.add_dead_letter(message_id, payload, "missing email body")
        store.add_event(message_id, "dead_letter", f"id={dl_id}")
        return {"route": "dead_letter", "message_id": message_id, "dead_letter_id": dl_id, "error": "missing email body"}

    try:
        extraction = extract_lead(payload)
    except ExtractionError as exc:
        dl_id = store.add_dead_letter(message_id, payload, str(exc))
        store.add_event(message_id, "dead_letter", f"id={dl_id}")
        return {"route": "dead_letter", "message_id": message_id, "dead_letter_id": dl_id, "error": str(exc)}

    data = extraction.model_dump()
    if extraction.confidence >= config.CONFIDENCE_THRESHOLD:
        lead, existing = _create_lead_or_duplicate(message_id, data, "synced", payload)
        if existing is not None:
            return {"route": "duplicate", "message_id": message_id, "lead": existing}
        assert lead is not None
        store.add_event(message_id, "extracted", f"confidence={extraction.confidence}")
        store.add_event(message_id, "crm_synced", lead["id"])
        store.notify("crm_synced", {"lead_id": lead["id"], "company": lead["company"]})
        _export_to_crm(lead)
        return {"route": "auto", "message_id": message_id, "lead": lead}

    lead, existing = _create_lead_or_duplicate(message_id, data, "needs_review", payload)
    if existing is not None:
        return {"route": "duplicate", "message_id": message_id, "lead": existing}
    assert lead is not None
    store.add_event(message_id, "extracted", f"confidence={extraction.confidence}")
    store.add_event(message_id, "needs_review", lead["id"])
    store.notify("review_needed", {"lead_id": lead["id"], "reason": f"confidence={extraction.confidence}"})
    return {"route": "needs_review", "message_id": message_id, "lead": lead}


def confirm_lead(lead_id: str, approve: bool = True) -> dict | None:
    store.init_db()
    lead = store.get_lead(lead_id)
    if not lead:
        return None
    if lead["status"] != "needs_review":
        return lead
    new_status = "synced" if approve else "rejected"
    if not store.transition_needs_review(lead_id, new_status):
        # Another concurrent reviewer already decided; do not notify twice.
        return store.get_lead(lead_id)
    lead = store.get_lead(lead_id)
    if not lead:
        return None
    store.add_event(lead["message_id"], "human_confirmed" if approve else "human_rejected", lead_id)
    if approve:
        store.add_event(lead["message_id"], "crm_synced", lead_id)
        store.notify("crm_synced", {"lead_id": lead_id, "company": lead.get("company", "")})
        _export_to_crm(lead)
    return lead


def replay_dead_letter(dl_id: int) -> dict | None:
    store.init_db()
    dl = store.get_dead_letter(dl_id)
    if not dl:
        return None
    if dl["status"] != "open":
        return {"route": "not_replayable", "status": dl["status"], "dead_letter_id": dl_id}
    if not store.claim_dead_letter(dl_id):
        fresh = store.get_dead_letter(dl_id)
        return {
            "route": "not_replayable",
            "status": fresh["status"] if fresh else "unknown",
            "dead_letter_id": dl_id,
        }

    attempt = int(dl.get("retry_count") or 0) + 1
    store.add_event(dl["message_id"], "dead_letter_replayed", f"id={dl_id} attempt={attempt}")
    try:
        payload = json.loads(dl["payload"])
    except (json.JSONDecodeError, TypeError) as exc:
        store.fail_dead_letter(dl_id, f"invalid dead-letter payload: {exc}")
        return {"route": "dead_letter", "dead_letter_id": dl_id, "error": "invalid dead-letter payload"}

    # allow re-processing even though the same message_id exists as an open dead letter:
    result = process_email(payload)
    if result.get("route") in ("auto", "needs_review", "duplicate"):
        store.resolve_dead_letter(dl_id)
    else:
        store.fail_dead_letter(dl_id, str(result.get("error", "replay failed")))
    return result