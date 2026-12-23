"""Configuration centralisée, lue uniquement depuis l'environnement ou le fichier .env."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR.parent / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Groq
    groq_api_key: SecretStr = SecretStr("")
    groq_model: str = "openai/gpt-oss-120b"
    # Utilisé quand le quota du modèle principal est épuisé (quota distinct chez Groq).
    groq_fallback_model: str = "openai/gpt-oss-20b"
    groq_transcription_model: str = "whisper-large-v3-turbo"
    groq_timeout_seconds: float = Field(default=20, gt=0, le=120)
    groq_max_retries: int = Field(default=2, ge=0, le=5)

    # Authentification
    secret_key: SecretStr
    access_token_expire_minutes: int = Field(default=30, gt=0)

    # Base de données
    db_host: str = "127.0.0.1"
    db_port: int = 3307
    db_user: str = "chatuser"
    db_password: SecretStr
    db_name: str = "ChatRestaurant"

    # HTTP
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    enable_docs: bool = False
    log_level: str = "INFO"

    # Limites (le palier gratuit Groq est d'environ 100 requêtes/jour par modèle)
    chat_rate_per_minute: int = Field(default=10, gt=0)
    global_llm_rate_per_minute: int = Field(default=20, gt=0)
    global_llm_rate_per_day: int = Field(default=180, gt=0)
    transcribe_rate_per_minute: int = Field(default=5, gt=0)
    auth_rate_per_minute: int = Field(default=10, gt=0)
    max_audio_bytes: int = Field(default=10 * 1024 * 1024, gt=0)

    # RAG
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    # Similarité cosinus minimale pour considérer qu'une question concerne un plat du menu.
    min_similarity: float = Field(default=0.45, ge=0, le=1)

    # Mémoire : les conversations sans commande sont effacées après cette durée d'inactivité.
    session_ttl_hours: int = Field(default=72, gt=0)

    @field_validator("secret_key")
    @classmethod
    def _strong_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("SECRET_KEY doit contenir au moins 32 caractères aléatoires")
        return value

    @property
    def cors_origins(self) -> list[str]:
        origins = [o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()]
        if "*" in origins:
            raise ValueError("ALLOWED_ORIGINS doit lister des origines explicites, pas '*'")
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
