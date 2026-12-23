"""Schémas d'entrée et de sortie de l'API."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, field_validator

MAX_MESSAGE_LENGTH = 1000


def _as_utc(value: datetime) -> datetime:
    """MySQL renvoie des dates naïves en UTC : on l'indique explicitement au client."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class User(BaseModel):
    email: str
    name: str


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105


class SignupForm(BaseModel):
    # Pas de str_strip_whitespace : il modifierait silencieusement le mot de passe.
    model_config = ConfigDict(extra="forbid")

    email: EmailStr = Field(max_length=191)
    password: str = Field(min_length=8, max_length=72)
    name: str = Field(min_length=1, max_length=100)

    @field_validator("password")
    @classmethod
    def _bcrypt_limit(cls, value: str) -> str:
        if len(value.encode()) > 72:
            raise ValueError("Le mot de passe dépasse 72 octets")
        return value

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Le nom est vide")
        return value.strip()


class StatusMessage(BaseModel):
    message: str


class ConversationCreate(StrictInput):
    title: str = Field(default="Nouvelle commande", min_length=1, max_length=100)


class Conversation(BaseModel):
    session_id: UUID
    title: str | None
    created_at: UtcDatetime
    status: str
    last_message: str | None = None


class Message(BaseModel):
    id: int
    text: str
    is_user: bool
    timestamp: UtcDatetime


class ChatRequest(StrictInput):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)
    session_id: UUID


class Commande(BaseModel):
    id: int
    nom: str
    type_viande: str | None
    legumes: str | None
    sauces: str | None
    taille: str | None
    table_numero: int | None
    quantite: int
    prix_total: int | None
    note: str | None
    created_at: UtcDatetime


class ChatResponse(BaseModel):
    response: str
    commandes: list[Commande] = []


class Transcription(BaseModel):
    text: str


class Health(BaseModel):
    status: str
    database: bool
    llm_configured: bool
    vector_store: bool
