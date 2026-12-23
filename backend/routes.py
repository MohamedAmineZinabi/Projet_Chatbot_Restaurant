"""Routes REST et WebSocket.

Chaque compte ne voit que ses propres conversations et commandes.
Les routes bloquantes sont des `def` : FastAPI les exécute dans un pool de threads.
"""

import asyncio
import logging
from typing import Annotated, Any
from uuid import UUID, uuid4

import mysql.connector
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Path,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.security import OAuth2PasswordRequestForm

import llm
from auth import CurrentUser, create_access_token, hash_password, user_from_token, verify_password
from config import get_settings
from database import db_cursor
from models import (
    ChatRequest,
    ChatResponse,
    Commande,
    Conversation,
    ConversationCreate,
    Message,
    SignupForm,
    StatusMessage,
    Token,
    Transcription,
    User,
)
from ordering import (
    Menu,
    State,
    is_complete,
    is_confirmation,
    item_total,
    next_step,
    reply_language,
    respond,
    saved_message,
    simple_answer,
)
from replies import TEXTS
from security import RateLimiter, clean_user_text, looks_like_injection

logger = logging.getLogger(__name__)
router = APIRouter()

_settings = get_settings()
chat_limiter = RateLimiter(_settings.chat_rate_per_minute, 60)
transcribe_limiter = RateLimiter(_settings.transcribe_rate_per_minute, 60)
auth_limiter = RateLimiter(_settings.auth_rate_per_minute, 60)
llm_minute_limiter = RateLimiter(_settings.global_llm_rate_per_minute, 60)
llm_day_limiter = RateLimiter(_settings.global_llm_rate_per_day, 86_400)

HISTORY_MESSAGES = 16  # 8 échanges ; au-delà, l'état structuré prend le relais
GREETING = (
    "Bonjour ! Je suis l'assistant SnackZinabi. Que souhaitez-vous commander ?\n"
    "Hello! You can also write in English.\n"
    "مرحبا! تقدر تكتب بالعربية ولا بالدارجة."
)
COMMANDE_COLUMNS = (
    "id, nom, type_viande, legumes, sauces, taille, table_numero, quantite, prix_total, note, "
    "created_at"
)
AUDIO_EXTENSIONS = {
    "audio/webm": "webm",
    "video/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}


# --- Comptes -----------------------------------------------------------------


def limit_auth(request: Request) -> None:
    auth_limiter.check(request.client.host if request.client else "unknown")


@router.post("/api/signup", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_auth)])
def signup(form: SignupForm) -> StatusMessage:
    hashed = hash_password(form.password)
    try:
        with db_cursor() as cursor:
            cursor.execute(
                "INSERT INTO users (email, name, hashed_password) VALUES (%s, %s, %s)",
                (form.email, form.name, hashed),
            )
    except mysql.connector.IntegrityError:
        raise HTTPException(400, "Cet e-mail est déjà utilisé") from None
    return StatusMessage(message="Compte créé")


@router.post("/api/login", dependencies=[Depends(limit_auth)])
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> Token:
    with db_cursor() as cursor:
        cursor.execute(
            "SELECT email, hashed_password, disabled FROM users WHERE email = %s",
            (form.username,),
        )
        user = cursor.fetchone()
    valid = verify_password(form.password, user["hashed_password"] if user else None)
    if not valid or not user or user["disabled"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Identifiants incorrects",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Token(access_token=create_access_token(user["email"]))


@router.get("/api/me")
def read_me(user: CurrentUser) -> User:
    return user


# --- Conversations -----------------------------------------------------------


def _owned_conversation(cursor: Any, session_id: UUID, user: User) -> dict[str, Any]:
    cursor.execute(
        "SELECT id, status, state FROM conversations "
        "WHERE session_id = %s AND user_email = %s FOR UPDATE",
        (str(session_id), user.email),
    )
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(404, "Conversation introuvable")
    return row


@router.post("/api/conversations", status_code=status.HTTP_201_CREATED)
def create_conversation(body: ConversationCreate, user: CurrentUser) -> Conversation:
    session_id = str(uuid4())
    with db_cursor() as cursor:
        cursor.execute(
            "INSERT INTO conversations (title, user_email, session_id) VALUES (%s, %s, %s)",
            (body.title, user.email, session_id),
        )
        conversation_id = cursor.lastrowid
        cursor.execute(
            "INSERT INTO messages (conversation_id, text, is_user) VALUES (%s, %s, FALSE)",
            (conversation_id, GREETING),
        )
        cursor.execute(
            "SELECT session_id, title, created_at, status FROM conversations WHERE id = %s",
            (conversation_id,),
        )
        return Conversation(**cursor.fetchone(), last_message=GREETING)


@router.get("/api/conversations")
def list_conversations(user: CurrentUser) -> list[Conversation]:
    with db_cursor() as cursor:
        cursor.execute(
            """
            SELECT c.session_id, c.title, c.created_at, c.status,
                   (SELECT LEFT(m.text, 200) FROM messages m
                    WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM conversations c
            WHERE c.user_email = %s
            ORDER BY c.id DESC LIMIT 100
            """,
            (user.email,),
        )
        return [Conversation(**row) for row in cursor.fetchall()]


@router.get("/api/messages/{session_id}")
def list_messages(session_id: UUID, user: CurrentUser) -> list[Message]:
    with db_cursor() as cursor:
        conversation = _owned_conversation(cursor, session_id, user)
        cursor.execute(
            "SELECT id, text, is_user, timestamp FROM messages "
            "WHERE conversation_id = %s ORDER BY id",
            (conversation["id"],),
        )
        return [Message(**row) for row in cursor.fetchall()]


# --- Chat --------------------------------------------------------------------


def _open_conversation(cursor: Any, session_id: UUID, user: User) -> tuple[int, State]:
    """Verrouille la conversation et renvoie son identifiant et sa mémoire."""
    row = _owned_conversation(cursor, session_id, user)
    if row["status"] != "en_cours":
        raise HTTPException(409, "Cette commande est déjà confirmée")
    state = State.model_validate_json(row["state"]) if row["state"] else State()
    return row["id"], state


def _history(cursor: Any, conversation_id: int) -> list[tuple[bool, str]]:
    cursor.execute(
        "SELECT text, is_user FROM messages WHERE conversation_id = %s ORDER BY id DESC LIMIT %s",
        (conversation_id, HISTORY_MESSAGES),
    )
    return [(bool(m["is_user"]), m["text"]) for m in reversed(cursor.fetchall())]


def _save_exchange(
    cursor: Any, conversation_id: int, user_text: str, reply: str, state: State
) -> None:
    cursor.executemany(
        "INSERT INTO messages (conversation_id, text, is_user) VALUES (%s, %s, %s)",
        [(conversation_id, user_text, True), (conversation_id, reply, False)],
    )
    # Le premier message du client sert de titre.
    cursor.execute(
        "UPDATE conversations SET state = %s, updated_at = NOW(), "
        "title = IF(title = 'Nouvelle commande', %s, title) WHERE id = %s",
        (state.model_dump_json(), user_text[:40], conversation_id),
    )


def _place_order(
    cursor: Any, conversation_id: int, user: User, state: State, menu: Menu
) -> list[Commande]:
    """Une ligne de commande par article. Les prix sont recalculés à partir du menu."""
    cursor.execute("UPDATE conversations SET status = 'terminee' WHERE id = %s", (conversation_id,))
    note = f"Allergies / régime : {', '.join(state.allergies)}"[:500] if state.allergies else None
    commandes = []
    for item in state.items:
        cursor.execute(
            """
            INSERT INTO commandes
                (nom, type_viande, legumes, sauces, taille, table_numero, quantite, prix_total,
                 note, conversation_id, user_email)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                item.plat,
                item.viande,
                ", ".join(item.legumes or []) or None,
                ", ".join(item.sauces or []) or None,
                item.taille,
                state.table,
                item.quantite,
                item_total(item, menu),
                note,
                conversation_id,
                user.email,
            ),
        )
        cursor.execute(
            f"SELECT {COMMANDE_COLUMNS} FROM commandes WHERE id = %s",  # noqa: S608
            (cursor.lastrowid,),
        )
        commandes.append(Commande(**cursor.fetchone()))
    return commandes


@router.post("/api/chat-rag")
def chat(
    body: ChatRequest, request: Request, background: BackgroundTasks, user: CurrentUser
) -> ChatResponse:
    """Le LLM analyse, le code vérifie et répond : aucun texte généré n'atteint le client."""
    chat_limiter.check(user.email)
    text = clean_user_text(body.message)
    if not text:
        raise HTTPException(400, "Message vide")
    retriever = request.app.state.retriever
    menu = retriever.menu

    with db_cursor() as cursor:
        conversation_id, state = _open_conversation(cursor, body.session_id, user)
        blocked = looks_like_injection(text)
        if blocked or is_confirmation(text):
            # Traité sans LLM. Une commande complète a toujours été affichée en récapitulatif.
            state = reply_language(state, text)
            commandes: list[Commande] = []
            if not blocked and is_complete(state):
                commandes = _place_order(cursor, conversation_id, user, state, menu)
                reply = saved_message(state, menu)
                background.add_task(notify_chefs, user.email, commandes)
            else:
                key = "off_topic" if blocked else "incomplete"
                reply = f"{TEXTS[state.lang][key]}\n\n{next_step(state, menu)}"
            _save_exchange(cursor, conversation_id, text, reply, state)
            return ChatResponse(response=reply, commandes=commandes)
        if simple := simple_answer(state, text, menu):
            state, reply = respond(state, simple, text, menu, retriever.search)
            _save_exchange(cursor, conversation_id, text, reply, state)
            return ChatResponse(response=reply)
        history = _history(cursor, conversation_id)

    # Aucune connexion MySQL n'est retenue pendant l'appel au LLM.
    llm_minute_limiter.check()
    llm_day_limiter.check()
    extraction = llm.extract(menu, state, history, text)
    with db_cursor() as cursor:
        # Relu sous verrou : la commande a pu changer pendant l'appel.
        conversation_id, state = _open_conversation(cursor, body.session_id, user)
        state, reply = respond(state, extraction, text, menu, retriever.search)
        _save_exchange(cursor, conversation_id, text, reply, state)
    return ChatResponse(response=reply)


@router.post("/api/transcribe")
def transcribe_audio(user: CurrentUser, file: Annotated[UploadFile, File()]) -> Transcription:
    transcribe_limiter.check(user.email)
    extension = AUDIO_EXTENSIONS.get((file.content_type or "").split(";")[0].strip().lower())
    if extension is None:
        raise HTTPException(415, "Format audio non pris en charge")
    max_bytes = get_settings().max_audio_bytes
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(413, "Enregistrement trop volumineux")
    if not content:
        raise HTTPException(400, "Enregistrement vide")
    return Transcription(text=llm.transcribe(f"audio.{extension}", content))


# --- Commandes (mode chef) ---------------------------------------------------


@router.get("/api/commandes")
def list_commandes(user: CurrentUser) -> list[Commande]:
    with db_cursor() as cursor:
        cursor.execute(
            f"SELECT {COMMANDE_COLUMNS} FROM commandes "  # noqa: S608
            "WHERE user_email = %s ORDER BY id",
            (user.email,),
        )
        return [Commande(**row) for row in cursor.fetchall()]


@router.delete("/api/commandes/{commande_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_commande(commande_id: Annotated[int, Path(gt=0)], user: CurrentUser) -> None:
    with db_cursor() as cursor:
        cursor.execute(
            "DELETE FROM commandes WHERE id = %s AND user_email = %s", (commande_id, user.email)
        )
        if cursor.rowcount == 0:
            raise HTTPException(404, "Commande introuvable")


chef_connections: dict[str, set[WebSocket]] = {}


async def notify_chefs(email: str, commandes: list[Commande]) -> None:
    for commande in commandes:
        payload = {"type": "new_commande", "commande": commande.model_dump(mode="json")}
        for ws in list(chef_connections.get(email, ())):
            try:
                await ws.send_json(payload)
            except Exception:
                logger.info("chef_websocket_gone")


@router.websocket("/ws/commandes")
async def websocket_commandes(websocket: WebSocket) -> None:
    """Le premier message doit être {"token": "..."} : un jeton dans l'URL finirait en logs."""
    if websocket.headers.get("origin") not in get_settings().cors_origins:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    email: str | None = None
    try:
        hello = await asyncio.wait_for(websocket.receive_json(), timeout=10)
        token = hello.get("token") if isinstance(hello, dict) else None
        user = await run_in_threadpool(user_from_token, token) if isinstance(token, str) else None
        if user is None:
            await websocket.close(code=1008)
            return
        email = user.email
        chef_connections.setdefault(email, set()).add(websocket)
        await websocket.send_json({"type": "ready"})
        while True:
            await websocket.receive_text()
    except (TimeoutError, ValueError, KeyError):
        await websocket.close(code=1008)
    except WebSocketDisconnect:
        pass
    finally:
        if email is not None:
            sockets = chef_connections.get(email, set())
            sockets.discard(websocket)
            if not sockets:
                chef_connections.pop(email, None)
