from __future__ import annotations

import hmac
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from app import store
from app.pipeline import confirm_lead, process_email, replay_dead_letter


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.init_db()
    yield


app = FastAPI(title="LeadFlow — AI Lead Automation", version="0.1.0", lifespan=lifespan)


class EmailPayload(BaseModel):
    message_id: str | None = None
    from_: str = ""
    subject: str = ""
    body: str = ""

    model_config = {"populate_by_name": True}


class ConfirmRequest(BaseModel):
    approve: bool = True


def require_api_token(x_api_token: str | None = Header(default=None)) -> None:
    """Optional guard for read/review endpoints: require X-API-Token when API_TOKEN is set."""
    expected = os.getenv("API_TOKEN")
    if expected and (x_api_token is None or not hmac.compare_digest(x_api_token, expected)):
        raise HTTPException(status_code=401, detail="invalid API token")


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/webhook/lead")
def webhook_lead(payload: dict, x_webhook_secret: str | None = Header(default=None)) -> dict:
    """Entry point: accepts an inbound email JSON. Idempotent by message_id.

    If WEBHOOK_SECRET is set in the environment, callers must send the same
    value in the X-Webhook-Secret header (optional shared-secret guard).
    """
    expected = os.getenv("WEBHOOK_SECRET")
    if expected and (x_webhook_secret is None or not hmac.compare_digest(x_webhook_secret, expected)):
        raise HTTPException(status_code=401, detail="invalid webhook secret")
    return process_email(payload)


@app.get("/leads", dependencies=[Depends(require_api_token)])
def leads() -> list[dict]:
    store.init_db()
    return store.list_leads()


@app.post("/leads/{lead_id}/confirm", dependencies=[Depends(require_api_token)])
def confirm(lead_id: str, req: ConfirmRequest) -> dict:
    lead = confirm_lead(lead_id, approve=req.approve)
    if not lead:
        raise HTTPException(status_code=404, detail="lead not found")
    return lead


@app.post("/dead-letters/{dl_id}/replay", dependencies=[Depends(require_api_token)])
def replay(dl_id: int) -> dict:
    res = replay_dead_letter(dl_id)
    if not res:
        raise HTTPException(status_code=404, detail="dead letter not found")
    return res