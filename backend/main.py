import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import mysql.connector
from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config import get_settings
from database import database_ready, delete_expired_sessions, init_db
from llm import LLMUnavailable
from logging_config import setup_logging
from models import Health
from rag import MenuRetriever, load_menu
from routes import router

settings = get_settings()
setup_logging(settings.log_level)
logger = logging.getLogger("chatrestaurant")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Cross-Origin-Resource-Policy": "same-site",
}
API_CSP = "default-src 'none'; frame-ancestors 'none'"


async def clean_sessions() -> None:
    while True:
        try:
            deleted = await run_in_threadpool(delete_expired_sessions, settings.session_ttl_hours)
            logger.info("sessions_cleaned", extra={"deleted": deleted})
        except mysql.connector.Error as exc:
            logger.warning("session_cleanup_failed", extra={"errno": exc.errno})
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await run_in_threadpool(init_db)
    app.state.retriever = await run_in_threadpool(
        MenuRetriever, load_menu(), settings.embedding_model, settings.min_similarity
    )
    logger.info(
        "startup_complete",
        extra={
            "models": [*settings.gemini_model_list, settings.groq_model],
            "vector_store": app.state.retriever.ready,
        },
    )
    cleaner = asyncio.create_task(clean_sessions())
    yield
    cleaner.cancel()


app = FastAPI(
    title="Chatbot Restaurant",
    lifespan=lifespan,
    docs_url="/docs" if settings.enable_docs else None,
    openapi_url="/openapi.json" if settings.enable_docs else None,
    redoc_url=None,
)


@app.middleware("http")
async def harden_and_log(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = uuid.uuid4().hex
    started = time.perf_counter()
    length = request.headers.get("content-length", "0")
    try:
        if not length.isdigit() or int(length) > settings.max_audio_bytes + 64 * 1024:
            response: Response = JSONResponse({"detail": "Requête trop volumineuse"}, 413)
        else:
            response = await call_next(request)
    except Exception:
        # La trace reste dans les logs ; le client ne reçoit qu'un identifiant.
        logger.exception("unhandled_error", extra={"request_id": request_id})
        response = JSONResponse({"detail": "Erreur interne", "request_id": request_id}, 500)

    response.headers.update(SECURITY_HEADERS)
    if not settings.enable_docs:
        response.headers["Content-Security-Policy"] = API_CSP
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "request",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )
    return response


# Ajouté en dernier, donc le plus externe : les erreurs portent aussi les en-têtes CORS.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,  # authentification par en-tête Bearer, sans cookie
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    # La réponse par défaut renvoie les valeurs saisies, mot de passe compris.
    errors = [{"field": str(e["loc"][-1]), "message": e["msg"]} for e in exc.errors()]
    return JSONResponse({"detail": "Données invalides", "errors": errors}, 422)


@app.exception_handler(LLMUnavailable)
async def llm_unavailable(_: Request, exc: LLMUnavailable) -> JSONResponse:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return JSONResponse({"detail": exc.message}, 503, headers=headers)


@app.exception_handler(mysql.connector.Error)
async def database_error(_: Request, exc: mysql.connector.Error) -> JSONResponse:
    logger.error("database_error", extra={"errno": exc.errno})
    return JSONResponse({"detail": "Service momentanément indisponible"}, 503)


@app.get("/health")
def health(request: Request, response: Response) -> Health:
    database = database_ready()
    llm_configured = bool(settings.gemini_model_list or settings.groq_api_key.get_secret_value())
    ready = database and llm_configured
    if not ready:
        response.status_code = 503
    return Health(
        status="ok" if ready else "unavailable",
        database=database,
        llm_configured=llm_configured,
        vector_store=request.app.state.retriever.ready,
    )


app.include_router(router)
