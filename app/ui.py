from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Streamlit Community Cloud exposes secrets via st.secrets, not env vars.
try:
    for _k in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "LLM_MODEL", "LLM_FAKE", "CONFIDENCE_THRESHOLD"):
        if _k in st.secrets and not os.getenv(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:
    pass

from app import store  # noqa: E402
from app.pipeline import confirm_lead, process_email, replay_dead_letter  # noqa: E402

st.set_page_config(page_title="LeadFlow — AI Lead Automation", page_icon="📬", layout="wide")
st.title("📬 LeadFlow — inbound email → validated lead → CRM")
store.init_db()


def _budget(lead: dict) -> str:
    lo, hi = lead.get("budget_min"), lead.get("budget_max")
    if lo is None and hi is None:
        return "—"
    if lo == hi:
        return f"{lo:,.0f}"
    return f"{lo:,.0f} – {hi:,.0f}"


def _lead_card(lead: dict) -> None:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Company", lead.get("company") or "—")
    c2.metric("Contact", lead.get("contact_name") or "—")
    c3.metric("Budget", _budget(lead))
    c4.metric("Confidence", f"{lead.get('confidence', 0):.2f}")
    st.caption(
        f"id: {lead['id']} · status: {lead['status']} · email: {lead.get('email') or '—'} · "
        f"need: {lead.get('need_summary') or '—'}"
    )


leads = store.list_leads()
pending = [lead for lead in leads if lead["status"] == "needs_review"]
synced = [lead for lead in leads if lead["status"] == "synced"]

with st.sidebar:
    st.markdown("**Extractor**")
    if os.getenv("LLM_FAKE") == "1":
        st.success("Offline rule-based extractor (LLM_FAKE=1)")
    else:
        st.info("Real LLM from `.env`")
    st.caption("Offline demo: `LLM_FAKE=1 streamlit run app/ui.py`")
    st.divider()
    st.metric("Leads", len(leads))
    st.metric("Needs review", len(pending))
    st.metric("Synced to CRM", len(synced))

tab_new, tab_review, tab_all, tab_dl = st.tabs(["New email", "Review queue", "All leads", "Dead letters"])

# ---------------------------------------------------------------- New email
with tab_new:
    mid_default = st.session_state.get("mid_default", f"web-{uuid.uuid4().hex[:6]}")
    col1, col2 = st.columns(2)
    message_id = col1.text_input("message_id", value=mid_default, key="message_id")
    sender = col2.text_input("from", value="zhang.wei@yungan.com", key="sender")
    subject = st.text_input("subject", value="采购咨询：智能知识库", key="subject")
    body = st.text_area(
        "body",
        value="我们是昆明云杉科技有限公司，想采购你们的智能知识库产品，预算 5 到 8 万，联系人：张伟，邮箱 zhang.wei@yungan.com。",
        key="body",
        height=120,
    )
    submitted = st.button("Process email", key="submit_btn", type="primary")

    if submitted:
        payload = {"message_id": message_id, "from": sender, "subject": subject, "body": body}
        st.session_state.last_result = process_email(payload)
        st.session_state.mid_default = f"web-{uuid.uuid4().hex[:6]}"
        st.rerun()

    res = st.session_state.get("last_result")
    if res:
        route = res.get("route")
        if route == "auto":
            st.success(f"route: auto — validated and synced straight to CRM ({res['lead']['id']})")
        elif route == "duplicate":
            st.info(f"route: duplicate — same message_id already processed, returning existing lead ({res['lead']['id']})")
        elif route == "needs_review":
            st.warning(f"route: needs_review — confidence {res['lead']['confidence']:.2f} below threshold, waiting for a human")
        elif route == "dead_letter":
            st.error(f"route: dead_letter — {res.get('error')} (dead letter #{res.get('dead_letter_id')})")
        if res.get("lead"):
            _lead_card(res["lead"])

# ---------------------------------------------------------------- Review queue
with tab_review:
    if not pending:
        st.info("No leads waiting for human review.")
    for lead in pending:
        with st.expander(f"{lead.get('company') or '(unknown company)'} · confidence {lead.get('confidence', 0):.2f}"):
            _lead_card(lead)
            st.code(lead.get("raw_email") or "", language="json")
            c1, c2 = st.columns(2)
            if c1.button("Approve → CRM", key=f"approve_{lead['id']}", type="primary"):
                confirm_lead(lead["id"], True)
                st.rerun()
            if c2.button("Reject", key=f"reject_{lead['id']}"):
                confirm_lead(lead["id"], False)
                st.rerun()

# ---------------------------------------------------------------- All leads
with tab_all:
    if not leads:
        st.info("No leads yet — submit an email in the New email tab.")
    else:
        st.dataframe(
            [
                {
                    "id": lead["id"],
                    "message_id": lead["message_id"],
                    "company": lead.get("company"),
                    "contact": lead.get("contact_name"),
                    "email": lead.get("email"),
                    "budget": _budget(lead),
                    "confidence": lead.get("confidence"),
                    "status": lead["status"],
                    "created_at": lead.get("created_at"),
                }
                for lead in leads
            ],
            width="stretch",
        )

# ---------------------------------------------------------------- Dead letters
with tab_dl:
    dead_letters = store.list_dead_letters()
    if not dead_letters:
        st.info("No dead letters.")
    for dl in dead_letters:
        with st.expander(f"#{dl['id']} · {dl['message_id']} · {dl['status']}"):
            st.write("Error:", dl["error"])
            st.code(dl["payload"], language="json")
            if dl["status"] == "open" and st.button("Replay", key=f"replay_{dl['id']}"):
                st.session_state.last_result = replay_dead_letter(dl["id"])
                st.rerun()