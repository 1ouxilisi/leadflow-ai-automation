from __future__ import annotations

import json

from app import config, store
from app.extractor import ExtractionError, extract_lead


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
        lead = store.create_lead(message_id, data, "synced", payload)
        store.add_event(message_id, "extracted", f"confidence={extraction.confidence}")
        store.add_event(message_id, "crm_synced", lead["id"])
        store.notify("crm_synced", {"lead_id": lead["id"], "company": lead["company"]})
        return {"route": "auto", "message_id": message_id, "lead": lead}

    lead = store.create_lead(message_id, data, "needs_review", payload)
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
    lead = store.update_lead_status(lead_id, new_status)
    store.add_event(lead["message_id"], "human_confirmed" if approve else "human_rejected", lead_id)
    if approve:
        store.add_event(lead["message_id"], "crm_synced", lead_id)
        store.notify("crm_synced", {"lead_id": lead_id, "company": lead.get("company", "")})
    return lead


def replay_dead_letter(dl_id: int) -> dict | None:
    store.init_db()
    dl = store.get_dead_letter(dl_id)
    if not dl:
        return None
    payload = json.loads(dl["payload"])
    store.resolve_dead_letter(dl_id)
    store.add_event(dl["message_id"], "dead_letter_replayed", f"id={dl_id}")
    # allow re-processing even though the same message_id exists as an open dead letter:
    result = process_email(payload)
    return result