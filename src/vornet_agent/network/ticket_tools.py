"""Ticket tools backed by Neon Postgres."""

from __future__ import annotations
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from vornet_agent.config import settings
from vornet_agent.network import ops_db

VALID_URGENCY = {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
VALID_CATEGORY = {
    "network_performance", "device_down", "config_issue",
    "wireless", "hardware", "physical", "security", "other",
}


class TriageResult(BaseModel):
    urgency: str = Field(description="CRITICAL | HIGH | MEDIUM | LOW")
    category: str = Field(description="network_performance | device_down | config_issue | wireless | hardware | physical | security | other")
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str


@tool
def list_tickets(status: str = "open") -> str:
    """List tickets by status ('open', 'needs_review', 'all')."""
    if status == "all":
        rows = ops_db.query_all("SELECT id::text, title, status, urgency_ai, urgency_final, category, confidence, device_id::text FROM tickets ORDER BY created_at DESC")
    else:
        rows = ops_db.query_all("SELECT id::text, title, status, urgency_ai, urgency_final, category, confidence, device_id::text FROM tickets WHERE status=%s ORDER BY created_at DESC", (status,))
    if not rows:
        return "No tickets found."
    return "\n".join(
        f"{r['id']} | {r['status']} | urg={r['urgency_final'] or r['urgency_ai'] or '-'} "
        f"| cat={r['category'] or '-'} | conf={r['confidence']} | {r['title']}"
        for r in rows
    )


@tool
def get_ticket(ticket_id: str) -> str:
    """Read full ticket details including AI triage and reply."""
    r = ops_db.query_one("SELECT * FROM tickets WHERE id=%s", (ticket_id,))
    if not r:
        return f"Ticket {ticket_id} not found."
    return (
        f"ID: {r['id']}\nTitle: {r['title']}\nDescription: {r['description']}\n"
        f"Reporter: {r.get('reporter_name')}\nDevice: {r.get('device_id')}\n"
        f"Status: {r['status']}\nUrgency AI: {r.get('urgency_ai')} | Final: {r.get('urgency_final')}\n"
        f"Category: {r.get('category')} | Confidence: {r.get('confidence')}\n"
        f"Reasoning: {r.get('ai_reasoning')}\nReply: {r.get('ai_reply')}"
    )


@tool
def triage_ticket(ticket_id: str) -> str:
    """Classify ticket urgency & category using LLM zero-shot reasoning."""
    r = ops_db.query_one("SELECT * FROM tickets WHERE id=%s", (ticket_id,))
    if not r:
        return f"Ticket {ticket_id} not found."

    from langchain.chat_models import init_chat_model
    llm = init_chat_model(settings.model_identifier, temperature=0)
    structured = llm.with_structured_output(TriageResult)

    system = (
        "Kamu Network Operations triage AI. Klasifikasikan tiket.\n"
        "Urgency: CRITICAL (<15m, layanan mati total), HIGH (<1j, degradasi serius), "
        "MEDIUM (<4j, gangguan terbatas), LOW (bisa dijadwalkan).\n"
        "Category: network_performance, device_down, config_issue, wireless, hardware, physical, security, other.\n"
        "Confidence 0.0-1.0 sesuai kejelasan deskripsi."
    )
    user_prompt = (
        f"Title: {r['title']}\nDescription: {r['description']}\n"
        f"Reporter: {r.get('reporter_name')}\nDevice: {r.get('device_id') or 'unknown'}"
    )

    try:
        result: TriageResult = structured.invoke(
            [{"role": "system", "content": system}, {"role": "user", "content": user_prompt}]
        )
    except Exception as e:
        return f"Triage failed: {e}"

    urgency = result.urgency.upper() if result.urgency.upper() in VALID_URGENCY else "MEDIUM"
    category = result.category if result.category in VALID_CATEGORY else "other"
    confidence = float(result.confidence)
    status = "needs_review" if confidence < 0.7 else "open"

    ops_db.execute(
        "UPDATE tickets SET urgency_ai=%s, category=%s, confidence=%s, ai_reasoning=%s, status=%s WHERE id=%s",
        (urgency, category, confidence, result.reasoning, status, ticket_id),
    )
    return (
        f"Triage {ticket_id}: urgency={urgency}, category={category}, "
        f"confidence={confidence:.2f}, status={status}\nReasoning: {result.reasoning}"
    )


@tool
def reply_ticket(ticket_id: str, message: str) -> str:
    """Reply ONLY for LOW/MEDIUM urgency with confidence >= 0.7. Reject otherwise."""
    r = ops_db.query_one("SELECT * FROM tickets WHERE id=%s", (ticket_id,))
    if not r:
        return f"Ticket {ticket_id} not found."
    urg = (r.get("urgency_final") or r.get("urgency_ai") or "").upper()
    conf = float(r.get("confidence") or 0)
    if urg in ("CRITICAL", "HIGH") or conf < 0.7:
        return (
            f"Reply ditolak: tiket {ticket_id} urgensi={urg}, confidence={conf}. "
            "Auto-reply hanya untuk LOW/MEDIUM confidence>=0.7. Eskalasi ke manusia."
        )
    ops_db.execute(
        "UPDATE tickets SET ai_reply=%s, replied_at=now(), status='waiting_reply' WHERE id=%s",
        (message, ticket_id),
    )
    return f"Reply tersimpan untuk {ticket_id} (status=waiting_reply)."
