from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from app import config


class ExtractionError(Exception):
    pass


class LeadExtraction(BaseModel):
    company: str = ""
    contact_name: str = ""
    email: str = ""
    need_summary: str
    budget_min: float | None = None
    budget_max: float | None = None
    intent_score: int = Field(ge=0, le=100)
    confidence: float = Field(ge=0, le=1)

    @field_validator("email")
    @classmethod
    def email_format(cls, v: str) -> str:
        if v and not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", v):
            raise ValueError("invalid email address")
        return v


SYSTEM_PROMPT = """你是销售线索抽取器。把邮件内容抽取为 JSON，只输出 JSON，不要解释：
{
  "company": string,
  "contact_name": string,
  "email": string,
  "need_summary": string (一句话中文),
  "budget_min": number|null (单位：元),
  "budget_max": number|null (单位：元),
  "intent_score": integer 0-100,
  "confidence": number 0-1
}
confidence 表示你对抽取结果完整度与准确度的把握：缺公司名、邮箱或缺预算都应降低 confidence（低于 0.7）；如果公司名、邮箱、预算和明确的采购/演示意向都齐全，应给 0.8 以上，不要卡在 0.7 附近。"""


def _fake_extract(payload: dict) -> LeadExtraction:
    """Deterministic rule-based extractor for offline tests/eval (LLM_FAKE=1)."""
    text = f"{payload.get('subject', '')}\n{payload.get('body', '')}".strip()
    if len(text) < 8:
        raise ExtractionError("email body too short to extract")

    company_m = re.search(
        r"([\u4e00-\u9fffA-Za-z0-9]{2,20}(?:有限公司|集团|科技|教育|物流|银行|医院|工作室|制造))",
        text,
    )
    company = company_m.group(1) if company_m else ""
    company = re.sub(r"^(?:我们是来自|我们是|我们来自|我是|来自|是)", "", company).strip()

    email_m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    email = email_m.group(0) if email_m else ""

    contact_m = re.search(r"联系人[:：]\s*([\u4e00-\u9fffA-Za-z]{2,4})", text)
    contact = contact_m.group(1) if contact_m else ""

    budget_min = budget_max = None
    rng = re.search(r"预算[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(?:万)?\s*(?:到|至|-|~|—)\s*(\d+(?:\.\d+)?)\s*万", text)
    one = re.search(r"预算[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(万)?", text)
    if rng:
        lo, hi = float(rng.group(1)), float(rng.group(2))
        budget_min, budget_max = lo * 10000, hi * 10000
    elif one:
        val = float(one.group(1)) * (10000 if one.group(2) else 1)
        budget_min = budget_max = val

    missing = []
    if not company:
        missing.append("company")
    if not email:
        missing.append("email")
    if budget_min is None:
        missing.append("budget")

    intent = 85 if any(k in text for k in ("采购", "报价", "演示", "试用", "预算", "合作", "代理", "价格")) else 50
    confidence = round(0.95 - 0.2 * len(missing), 2)

    return LeadExtraction(
        company=company,
        contact_name=contact,
        email=email,
        need_summary=re.sub(r"\s+", " ", text)[:60],
        budget_min=budget_min,
        budget_max=budget_max,
        intent_score=intent,
        confidence=confidence,
    )


def _real_extract(payload: dict) -> LeadExtraction:
    if not os.getenv("OPENAI_API_KEY"):
        raise ExtractionError("OPENAI_API_KEY is not set")
    from openai import OpenAI

    client = OpenAI(
        api_key=os.getenv("OPENAI_API_KEY"),
        base_url=os.getenv("OPENAI_BASE_URL") or None,
        timeout=config.LLM_TIMEOUT_S,
        max_retries=config.LLM_MAX_RETRIES,
    )
    resp = client.chat.completions.create(
        model=config.LLM_MODEL,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
    )
    raw = (resp.choices[0].message.content or "").strip()
    try:
        data: Any = json.loads(raw)
        return LeadExtraction(**data)
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        raise ExtractionError(f"invalid extraction JSON: {exc}") from exc


def _call_with_retry(fn, payload: dict, retries: int = 2):
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            return fn(payload)
        except ExtractionError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(0.1 * (attempt + 1))
    raise ExtractionError(f"extractor failed after retry: {last_exc}")


def extract_lead(payload: dict) -> LeadExtraction:
    fn = _fake_extract if os.getenv("LLM_FAKE") == "1" else _real_extract
    return _call_with_retry(fn, payload)