import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from core.deps import require_role
from core.schemas import EscalationOut, HumanReviewCreate, HumanReviewOut
from db.models import (Escalation, EscalationStatus, HumanReview, Message, MessageSender,
                        ReviewAction, Ticket, TicketStatus, User, UserRole)
from db.session import get_db

router = APIRouter(prefix="/escalations", tags=["escalations"])


@router.get("/queue", response_model=list[EscalationOut])
def list_escalation_queue(user: User = Depends(require_role(UserRole.human_agent, UserRole.admin)), db: Session = Depends(get_db)):
    rows = (db.query(Escalation, Ticket).join(Ticket, Ticket.id == Escalation.ticket_id)
            .filter(Escalation.status == EscalationStatus.pending).order_by(Escalation.created_at.asc()).all())
    return [EscalationOut(id=esc.id, ticket_id=esc.ticket_id, reason=esc.reason, status=esc.status.value,
                           draft_response=esc.draft_response, draft_confidence=esc.draft_confidence,
                           sources=esc.sources, created_at=esc.created_at, ticket_subject=ticket.subject,
                           ticket_body=ticket.body, ticket_category=ticket.category) for esc, ticket in rows]


@router.post("/{escalation_id}/review", response_model=HumanReviewOut)
def review_escalation(escalation_id: uuid.UUID, payload: HumanReviewCreate,
                       user: User = Depends(require_role(UserRole.human_agent, UserRole.admin)), db: Session = Depends(get_db)):
    escalation = db.get(Escalation, escalation_id)
    if escalation is None:
        raise HTTPException(status_code=404, detail="Escalation not found")
    if escalation.status != EscalationStatus.pending:
        raise HTTPException(status_code=400, detail="This escalation has already been reviewed")

    ticket = db.get(Ticket, escalation.ticket_id)

    if payload.action == "approve":
        final_text = escalation.draft_response
        ticket.status = TicketStatus.resolved
    elif payload.action == "edit":
        if not payload.final_response:
            raise HTTPException(status_code=400, detail="final_response is required when editing")
        final_text = payload.final_response
        ticket.status = TicketStatus.resolved
    else:
        final_text = None
        ticket.status = TicketStatus.rejected

    review = HumanReview(escalation_id=escalation.id, reviewer_id=user.id, action=ReviewAction(payload.action),
                          final_response=final_text, notes=payload.notes)
    db.add(review)
    escalation.status = EscalationStatus.resolved

    if final_text is not None:
        db.add(Message(ticket_id=ticket.id, sender_type=MessageSender.human_agent, content=final_text,
                        meta={"escalation_id": str(escalation.id), "review_action": payload.action}))

    db.commit(); db.refresh(review)
    return review
