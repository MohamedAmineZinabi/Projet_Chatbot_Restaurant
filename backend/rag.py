"""Menu et recherche hybride : mots du menu (toutes langues) puis embeddings multilingues."""

import json
import logging
from pathlib import Path
from typing import Any

import faiss
import numpy as np
from fastembed import TextEmbedding

from replies import TEXTS
from vocabulary import label, mentions, tokenize

logger = logging.getLogger(__name__)

MENU_PATH = Path(__file__).resolve().parent / "chatbot_snack.json"
OPTION_KEYS = ("types_viande", "legumes_possibles", "sauces_possibles", "taille")


def load_menu(path: Path = MENU_PATH) -> list[dict[str, Any]]:
    plats = json.loads(path.read_text(encoding="utf-8"))["plats"]
    menu = [p for p in plats if p.get("disponible", True)]
    if not menu:
        raise ValueError("Le menu ne contient aucun plat disponible")
    for dish in menu:
        prices = dish["prix_MAD"]
        missing = [t for t in dish["taille"] if t not in prices and "normal" not in prices]
        if missing:
            raise ValueError(f"Prix manquant pour {dish['nom']} : {missing}")
    return menu


def describe(dish: dict[str, Any]) -> str:
    """Fiche indexée, dans toutes les langues du chatbot."""
    parts = [dish["description"]]
    for lang in TEXTS:
        options = [label(o, lang) for key in OPTION_KEYS for o in dish[key]]
        parts.append(f"{label(dish['nom'], lang)} : {', '.join(options)}")
    return "\n".join(parts)


class MenuRetriever:
    """Recherche fermée : une question sans rapport avec le menu ne renvoie rien."""

    def __init__(
        self, menu: list[dict[str, Any]], embedding_model: str, min_similarity: float
    ) -> None:
        self.menu = menu
        self.min_similarity = min_similarity
        self._embedder: TextEmbedding | None = None
        self._index: Any = None
        try:
            embedder = TextEmbedding(embedding_model)
            vectors = self._embed(embedder, [describe(d) for d in menu])
            index = faiss.IndexFlatIP(vectors.shape[1])
            index.add(vectors)
            self._embedder, self._index = embedder, index
        except Exception:
            # La recherche par mots du menu continue de fonctionner.
            logger.exception("vector_store_unavailable")

    @staticmethod
    def _embed(embedder: TextEmbedding, texts: list[str]) -> Any:
        vectors = np.asarray(list(embedder.embed(texts)), dtype="float32")
        faiss.normalize_L2(vectors)
        return vectors

    @property
    def ready(self) -> bool:
        return self._index is not None

    def similarities(self, query: str) -> list[tuple[float, dict[str, Any]]]:
        """Plats du plus proche au plus éloigné, avec leur similarité cosinus."""
        if self._embedder is None:
            return []
        try:
            scores, ids = self._index.search(self._embed(self._embedder, [query]), len(self.menu))
        except Exception:
            logger.exception("vector_search_failed")
            return []
        return [(float(s), self.menu[i]) for s, i in zip(scores[0], ids[0], strict=True) if i >= 0]

    def search(self, query: str) -> list[dict[str, Any]]:
        words = tokenize(query)
        named = [d for d in self.menu if mentions(words, d["nom"])]
        if named:
            return named
        by_option = [
            d for d in self.menu if any(mentions(words, o) for k in OPTION_KEYS for o in d[k])
        ]
        if by_option:
            return by_option
        return [d for score, d in self.similarities(query) if score >= self.min_similarity]
