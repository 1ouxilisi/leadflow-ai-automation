from __future__ import annotations

import hmac
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app import store
from app.pipeline import confirm_lead, process_email, replay_dead_letter
from app.security import RateLimiter, add_body_size_limit, client_key

limiter = RateLimiter()


def reset_rate_limiter() -> None:
    limiter.reset()


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.init_db()
    yield


app = FastAPI(title="LeadFlow — AI Lead Automation", version="0.2.0", lifespan=lifespan)
add_body_size_limit(app)


class EmailPayload(BaseModel):
    message_id: str | None = Field(default=None, max_length=128)
    from_: str = Field(default="", alias="from", max_length=320)
    subject: str = Field(default="", max_length=500)
    body: str = Field(default="", max_length=20000)

    model_config = ConfigDict(populate_by_name=True)


class ConfirmRequest(BaseModel):
    approve: bool = True


def require_api_token(x_api_token: str | None = Header(default=None, alias="X-API-Token")) -> None:
    expected = os.getenv("API_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="API_TOKEN is not configured")
    if not x_api_token or not hmac.compare_digest(x_api_token, expected):
        raise HTTPException(status_code=401, detail="invalid API token")


def require_webhook_secret(x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret")) -> None:
    expected = os.getenv("WEBHOOK_SECRET", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="WEBHOOK_SECRET is not configured")
    if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, expected):
        raise HTTPException(status_code=401, detail="invalid webhook secret")


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/webhook/lead", dependencies=[Depends(require_webhook_secret)])
def webhook_lead(payload: EmailPayload, request: Request) -> dict:
    limiter.check(client_key(request))
    return process_email(payload.model_dump(by_alias=True))


@app.get("/leads", dependencies=[Depends(require_api_token)])
def leads(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[dict]:
    store.init_db()
    return store.list_leads(limit=limit, offset=offset)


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
    if res.get("route") == "not_replayable":
        raise HTTPException(status_code=409, detail={"message": "dead letter is not open", "status": res.get("status")})
    return res