import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, field_validator

from db.models import MessageSender, TicketStatus, UserRole

# bcrypt only uses the first 72 bytes of a password and silently truncates
# (or raises) beyond that, so cap the input to avoid silently weakening long
# passwords. 8 is a reasonable floor for a usable minimum.
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72


class UserCreate(BaseModel):
    email: EmailStr
    password: str
    full_name: str

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        if len(value) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
        if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
            raise ValueError(f"password must be at most {MAX_PASSWORD_BYTES} bytes")
        return value


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: UserRole
    class Config:
        from_attributes = True


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class TicketCreate(BaseModel):
    subject: str
    body: str


class MessageOut(BaseModel):
    id: uuid.UUID
    sender_type: MessageSender
    content: str
    meta: dict | None
    created_at: datetime
    class Config:
        from_attributes = True


class TicketOut(BaseModel):
    id: uuid.UUID
    subject: str
    body: str
    category: str | None
    urgency: str | None
    sentiment: str | None
    status: TicketStatus
    created_at: datetime
    updated_at: datetime
    class Config:
        from_attributes = True


class TicketDetailOut(TicketOut):
    messages: list[MessageOut] = []


class EscalationOut(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID
    reason: str
    status: str
    draft_response: str
    draft_confidence: float | None
    sources: list | None
    created_at: datetime
    ticket_subject: str
    ticket_body: str
    ticket_category: str | None
    class Config:
        from_attributes = True


class HumanReviewCreate(BaseModel):
    action: Literal["approve", "edit", "reject"]
    final_response: str | None = None
    notes: str | None = None


class HumanReviewOut(BaseModel):
    id: uuid.UUID
    escalation_id: uuid.UUID
    action: str
    final_response: str | None
    notes: str | None
    created_at: datetime
    class Config:
        from_attributes = True
