"""Modèles d'embeddings.

- ``SentenceTransformerEmbedder`` : le vrai modèle (par défaut BAAI/bge-m3, dimension 1024).
- ``HashEmbedder`` : embedder déterministe sans téléchargement, pour les tests et la CI.
  Il ne comprend pas le sens des mots : il ne sert qu'à vérifier la plomberie du pipeline
  (chunking, indexation, filtres). Ne jamais l'utiliser pour juger la qualité du retrieval.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import unicodedata
from typing import Protocol

DEFAULT_MODEL = "BAAI/bge-m3"

_WORD_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = frozenset(
    "le la les un une des du de d l au aux et ou en a est sont ce ces cette que qui quoi "
    "par pour sur dans avec sans ne pas plus se sa son ses leur leurs il elle ils elles "
    "on y nous vous je tu comment quelle quel quelles quels peut faut ont fait".split()
)


class Embedder(Protocol):
    name: str
    dimension: int

    def encode(self, texts: list[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Sac de mots haché (feature hashing), normalisé L2."""

    def __init__(self, dimension: int = 384) -> None:
        self.dimension = dimension
        self.name = f"hash-{dimension}"

    @staticmethod
    def _tokens(text: str) -> list[str]:
        text = unicodedata.normalize("NFKD", text.lower())
        text = "".join(ch for ch in text if not unicodedata.combining(ch))
        words = [w for w in _WORD_RE.findall(text) if len(w) > 1 and w not in _STOPWORDS]
        return [w[:6] for w in words]   # racinisation grossière : « couleurs » ~ « couleur »

    def _vector(self, text: str) -> list[float]:
        counts: dict[str, int] = {}
        for token in self._tokens(text) or ["__vide__"]:
            counts[token] = counts.get(token, 0) + 1
        vector = [0.0] * self.dimension
        for token, count in counts.items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vector[value % self.dimension] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]


class SentenceTransformerEmbedder:
    """Embeddings via sentence-transformers (modèle local, téléchargé au premier lancement)."""

    def __init__(self, model_name: str, batch_size: int = 32) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - dépend de l'installation
            raise RuntimeError(
                "sentence-transformers n'est pas installé : pip install -r requirements-ingest.txt"
            ) from exc
        self.name = model_name
        self.batch_size = batch_size
        self.model = SentenceTransformer(model_name)
        self.dimension = int(self.model.get_sentence_embedding_dimension())

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors = self.model.encode(
            texts,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return vectors.tolist()


class TeiEmbedder:
    """Embeddings servis par Text Embeddings Inference (TEI, Hugging Face) : POST {url}/embed.

    Utilisé en production (séance 7) : le modèle bge-m3 tourne dans son propre conteneur, l'image de l'API
    n'embarque donc ni torch ni sentence-transformers (image < 350 Mo). TEI applique le même pooling (CLS) et
    la même normalisation L2 que sentence-transformers : les vecteurs déjà indexés dans Qdrant restent valables.
    """

    def __init__(self, url: str, model_name: str = DEFAULT_MODEL, batch_size: int = 32,
                 timeout: float = 60.0, transport: object | None = None) -> None:
        import httpx

        self.url = url.rstrip("/")
        self.name = model_name
        self.batch_size = batch_size  # TEI refuse par défaut plus de 32 textes par requête
        self._client = httpx.Client(timeout=timeout, transport=transport)  # type: ignore[arg-type]
        self._dimension: int | None = None

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            self._dimension = len(self.encode(["dimension"])[0])
        return self._dimension

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            resp = self._client.post(f"{self.url}/embed",
                                     json={"inputs": batch, "normalize": True, "truncate": True})
            resp.raise_for_status()
            vectors.extend([float(v) for v in vec] for vec in resp.json())
        if vectors and self._dimension is None:
            self._dimension = len(vectors[0])
        return vectors


def load_embedder(spec: str | None = None) -> Embedder:
    """``spec`` : nom d'un modèle sentence-transformers, ``hash`` ou ``hash:<dimension>``.

    Sans argument, utilise la variable EMBEDDING_MODEL_NAME, sinon BAAI/bge-m3.
    Si EMBEDDING_SERVICE_URL est défini (ex. http://embedder:80), le modèle est appelé par HTTP (TEI)
    au lieu d'être chargé dans le processus.
    """
    spec = spec or os.getenv("EMBEDDING_MODEL_NAME") or DEFAULT_MODEL
    if spec.lower().startswith("hash"):
        _, _, dimension = spec.partition(":")
        return HashEmbedder(int(dimension) if dimension else 384)
    service_url = os.getenv("EMBEDDING_SERVICE_URL", "").strip()
    if service_url:
        return TeiEmbedder(service_url, model_name=spec)
    return SentenceTransformerEmbedder(spec)
