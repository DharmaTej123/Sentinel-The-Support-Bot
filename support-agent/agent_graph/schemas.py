from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, Field

TicketCategory = Literal["billing", "refund", "technical", "account", "legal", "other"]
Urgency = Literal["low", "medium", "high"]
Sentiment = Literal["positive", "neutral", "negative", "frustrated"]


class TicketClassification(BaseModel):
    category: TicketCategory = Field(description="Best-fit category for this support ticket.")
    urgency: Urgency = Field(description="How time-sensitive this ticket appears to be.")
    sentiment: Sentiment = Field(description="The customer's emotional tone in the ticket body.")
    reasoning: str = Field(description="One sentence explaining the classification.")


class CriticEvaluation(BaseModel):
    passed: bool
    factual_grounding_score: float = Field(ge=0.0, le=1.0)
    policy_compliant: bool
    tone_appropriate: bool
    feedback: str


class DraftResponse(BaseModel):
    response_text: str
    confidence: float = Field(ge=0.0, le=1.0)
    sources_cited: list[str] = Field(default_factory=list)
    mentions_refund_or_compensation: bool
