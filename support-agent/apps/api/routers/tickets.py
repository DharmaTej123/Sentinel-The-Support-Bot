import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session, selectinload

from agent_graph.service import run_ticket_background
from core.deps import get_current_user, require_role
from core.schemas import TicketCreate, TicketDetailOut, TicketOut
from db.models import Message, MessageSender, Ticket, User, UserRole
from db.session import get_db

router = APIRouter(prefix="/tickets", tags=["tickets"])


@router.post("", response_model=TicketOut, status_code=status.HTTP_202_ACCEPTED)
def create_ticket(payload: TicketCreate, background_tasks: BackgroundTasks,
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ticket = Ticket(user_id=user.id, subject=payload.subject, body=payload.body)
    db.add(ticket); db.flush()
    db.add(Message(ticket_id=ticket.id, sender_type=MessageSender.user, content=payload.body))
    db.commit(); db.refresh(ticket)
    # Run the multi-agent pipeline off the request path so ticket creation
    # returns promptly. The background task owns its own DB session. Clients
    # poll GET /tickets/{id} for status (open -> processing -> resolved/pending_review).
    background_tasks.add_task(run_ticket_background, str(ticket.id))
    return ticket


@router.get("", response_model=list[TicketOut])
def list_tickets(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(Ticket)
    if user.role == UserRole.customer:
        query = query.filter(Ticket.user_id == user.id)
    return query.order_by(Ticket.created_at.desc()).all()


@router.get("/{ticket_id}", response_model=TicketDetailOut)
def get_ticket(ticket_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ticket = db.query(Ticket).options(selectinload(Ticket.messages)).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if user.role == UserRole.customer and ticket.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized to view this ticket")
    return ticket


@router.get("/queue/pending", response_model=list[TicketOut])
def list_pending_review_queue(user: User = Depends(require_role(UserRole.human_agent, UserRole.admin)), db: Session = Depends(get_db)):
    return db.query(Ticket).filter(Ticket.status == "pending_review").order_by(Ticket.created_at.asc()).all()
