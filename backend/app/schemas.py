"""Pydantic request/response models: they validate every input that reaches the API."""
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    name: str
    user_id: str


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: int | None = None


class ActionIn(BaseModel):
    confirm: bool


class RatingIn(BaseModel):
    rating: int = Field(ge=1, le=5)


class TicketCreateIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=4000)
    priority: str = Field(default="low", pattern="^(low|medium|high|critical)$")
    category: str = Field(default="general", max_length=40)
    order_id: str | None = Field(default=None, pattern=r"^ORD\d{4}$")


class TicketUpdateIn(BaseModel):
    status: str | None = Field(default=None, pattern="^(open|in_progress|resolved|closed)$")
    priority: str | None = Field(default=None, pattern="^(low|medium|high|critical)$")
    assign_to_me: bool = False


class AgentReplyIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class MessageOut(BaseModel):
    message_id: int
    sender: str
    message: str
    intent: str | None
    meta: dict
    timestamp: datetime

    model_config = {"from_attributes": True}
