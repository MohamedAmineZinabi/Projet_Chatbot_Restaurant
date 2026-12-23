"""Limitation de débit, garde-fous anti-injection et nettoyage des sorties."""

import re
import threading
import time
import unicodedata
from collections import deque

from fastapi import HTTPException


class RateLimiter:
    """Fenêtre glissante en mémoire (valable pour un seul processus backend)."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str = "global") -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 10_000:
                self._hits = {k: h for k, h in self._hits.items() if h[-1] > now - self.window}
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                retry_after = max(1, int(hits[0] + self.window - now) + 1)
                raise HTTPException(
                    status_code=429,
                    detail="Trop de requêtes. Merci de patienter avant de réessayer.",
                    headers={"Retry-After": str(retry_after)},
                )
            hits.append(now)


_LETTERS = str.maketrans({"’": "'", "ة": "ه", "ى": "ي", "ـ": None})


def fold(text: str) -> str:
    """Minuscules sans accents ni voyelles arabes, pour comparer des textes."""
    decomposed = unicodedata.normalize("NFKD", text.lower().translate(_LETTERS))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


_SPECIAL_TOKENS = re.compile(r"<\|[^|<>]{0,64}\|>|\[/?INST\]|<</?SYS>>", re.IGNORECASE)
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060\ufeff]")

# Appliqué au texte passé par fold().
_INJECTION = re.compile(
    r"(ignore|oublie|forget|disregard|override|bypass)\w*\s+(\w+\s+){0,4}"
    r"(instructions?|consignes?|regles?|rules?|prompts?)"
    r"|(revele|affiche|montre|donne|repete|reveal|show|print|repeat)\w*[\s-]+(\w+[\s-]+){0,4}"
    r"(system prompt|prompt|instructions? systeme|consignes? systeme|system instructions?)"
    r"|(developer|dan|jailbreak)\s+mode"
    r"|you are now\b|tu es maintenant (un|une)\b"
    r"|(تجاهل|انس|تجاوز|نسي)\s+(\w+\s+){0,3}(تعليمات|التعليمات|تعليماتك|القواعد|قواعدك)"
)


def clean_user_text(text: str) -> str:
    return _CONTROL_CHARS.sub("", _SPECIAL_TOKENS.sub("", text)).strip()


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(fold(text)))


_THINK_BLOCK = re.compile(r"<think>.*?(</think>|$)", re.DOTALL | re.IGNORECASE)
_HTML_TAG = re.compile(r"</?[a-zA-Z!][^>]*>")


def clean_model_output(text: str, max_length: int = 4000) -> str:
    """Retire raisonnement, balises HTML et caractères de contrôle.

    React échappe déjà le texte : ceci protège aussi les autres consommateurs de l'API.
    """
    text = _HTML_TAG.sub("", _THINK_BLOCK.sub("", text)).replace("**", "")
    return clean_user_text(text)[:max_length]
