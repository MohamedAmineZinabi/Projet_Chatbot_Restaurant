"""Mots de passe (bcrypt) et jetons d'accès (JWT)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from config import get_settings
from database import db_cursor
from models import User

ALGORITHM = "HS256"

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/login")

# Comparé quand l'e-mail est inconnu, pour que le temps de réponse ne révèle rien.
_DUMMY_HASH = bcrypt.hashpw(b"unused", bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str | None) -> bool:
    encoded = password.encode()
    if len(encoded) > 72:
        return False
    matches = bcrypt.checkpw(encoded, (hashed or _DUMMY_HASH).encode())
    return matches and hashed is not None


def create_access_token(email: str) -> str:
    settings = get_settings()
    expires = datetime.now(UTC) + timedelta(minutes=settings.access_token_expire_minutes)
    return jwt.encode(
        {"sub": email, "exp": expires},
        settings.secret_key.get_secret_value(),
        algorithm=ALGORITHM,
    )


def user_from_token(token: str) -> User | None:
    try:
        payload = jwt.decode(
            token,
            get_settings().secret_key.get_secret_value(),
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return None
    with db_cursor() as cursor:
        cursor.execute(
            "SELECT email, name, disabled FROM users WHERE email = %s", (payload["sub"],)
        )
        row = cursor.fetchone()
    if row is None or row["disabled"]:
        return None
    return User(email=row["email"], name=row["name"])


def get_current_user(token: Annotated[str, Depends(oauth2_scheme)]) -> User:
    user = user_from_token(token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalide ou expirée",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
