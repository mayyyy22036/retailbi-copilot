"""Moteur RAG hybride de RetailBI-Copilot (séance 3).

Pipeline (conforme à la consigne de la séance 3) :

    question ─┬─> recherche dense Qdrant (bge-m3, Top-20) ─┐
              └─> recherche lexicale BM25 (Top-20) ────────┴─> fusion RRF (k = 60, Top-20)
                  ─> reranking Cross-Encoder (bge-reranker-base, Top-5)
                  ─> contexte (sections parentes dédoublonnées) ─> LLM en streaming

Chaque étape est chronométrée (``timings`` en millisecondes) pour remplir la fiche d'évaluation.

Utilisation :
    engine = RAGEngine.from_env()
    async for event in engine.query_rag("Que contient la colonne sales_channel_id ?"):
        ...   # {"type": "retrieval"}, puis {"type": "token"} x N, puis {"type": "done"}

Les composants (client Qdrant, embedder, reranker, LLM) sont injectables : les tests les
remplacent par des versions hors ligne, sans modèle ni réseau.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import sys
import time
import unicodedata
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from rag_core.embeddings import Embedder, load_embedder  # noqa: E402
from rag_core.text import count_tokens  # noqa: E402

logger = logging.getLogger("rag_engine")

DEFAULT_RERANKER = "BAAI/bge-reranker-base"
NO_ANSWER = "Le corpus ne permet pas de conclure."

# Historique du prompt (évaluations Ragas sur le golden) :
# - v1 : Faithfulness 0,83 < 0,85. Le modèle ajoutait des exemples de culture générale.
# - v2 : interdit les ajouts ; mais refusait sèchement g13 (marge brute) sans donner la raison du corpus.
# - v3 (ci-dessous) : un indicateur « non calculable » selon le corpus = réponse argumentée, pas un refus.
SYSTEM_PROMPT_V1 = f"""Tu es RetailBI-Copilot, assistant d'analyse pour une enseigne de mode.
Règles strictes :
1. Réponds uniquement à partir des extraits numérotés fournis. N'invente aucun chiffre, aucune colonne, aucune formule.
2. Si les extraits ne contiennent pas l'information, réponds exactement : « {NO_ANSWER} »
3. Cite tes sources entre crochets, par exemple [1] ou [2].
4. Rappelle les limites indiquées dans les extraits (prix relatifs, stock synthétique, données personnelles).
5. Réponds en français, en 5 phrases maximum."""

SYSTEM_PROMPT = f"""Tu es RetailBI-Copilot, assistant d'analyse pour une enseigne de mode.
Règles strictes :
1. Chaque phrase de ta réponse doit être écrite dans les extraits numérotés. N'ajoute AUCUN exemple, AUCUNE
   hypothèse et AUCUNE connaissance générale, même si elle te semble vraie (par exemple sur l'entreprise H&M).
2. Si les extraits ne parlent pas du sujet de la question, réponds seulement : « {NO_ANSWER} », sans rien ajouter.
3. Si les extraits disent eux-mêmes qu'un indicateur n'est pas calculable ou pas disponible, dis-le et donne
   la raison écrite dans l'extrait (c'est une réponse, pas un refus).
4. Termine chaque phrase par sa source entre crochets, par exemple [1].
5. Mentionne une limite (prix relatifs, stock synthétique, données personnelles) seulement si elle concerne la question.
6. Réponds en français, en 3 phrases maximum, directement à la question."""


# --------------------------------------------------------------------------- #
# Candidats
# --------------------------------------------------------------------------- #
@dataclass
class Candidate:
    chunk_id: str
    doc_id: str
    section: str
    title: str
    content: str
    parent_id: str
    parent_content: str
    tokens: int
    scores: dict[str, float] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: dict) -> Candidate:
        return cls(
            chunk_id=str(payload.get("chunk_id", "")),
            doc_id=str(payload.get("doc_id", "")),
            section=str(payload.get("section", "")),
            title=str(payload.get("title", "")),
            content=str(payload.get("content", "")),
            parent_id=str(payload.get("parent_id") or payload.get("chunk_id", "")),
            parent_content=str(payload.get("parent_content") or payload.get("content", "")),
            tokens=int(payload.get("tokens") or count_tokens(str(payload.get("content", "")))),
        )

    def copy(self) -> Candidate:
        return Candidate(**{**self.__dict__, "scores": dict(self.scores)})

    @property
    def rerank_text(self) -> str:
        """Texte présenté au Cross-Encoder : section + contenu (même contexte que l'embedding)."""
        return f"{self.section}\n{self.content}"


# --------------------------------------------------------------------------- #
# BM25
# --------------------------------------------------------------------------- #
_WORD_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = frozenset(
    "le la les un une des du de d l au aux et ou en a est sont ce ces cette cet que qui quoi "
    "par pour sur dans avec sans ne pas plus se sa son ses leur leurs il elle ils elles on y "
    "nous vous je tu comment quelle quel quelles quels peut on faut ont fait etre avoir "
    "qu c s n est-ce alors donc si tout tous toute toutes".split()
)


def tokenize(text: str) -> list[str]:
    """Tokenisation BM25 : minuscules, sans accents, sans mots vides, pluriels simples retirés.

    Un identifiant comme ``colour_group_name`` est gardé entier (correspondance exacte) ET
    éclaté en ``colour``, ``group``, ``name`` (correspondance partielle).
    """
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    tokens: list[str] = []
    for word in _WORD_RE.findall(text):
        parts = [word] + ([p for p in word.split("_") if p] if "_" in word else [])
        for part in parts:
            if len(part) < 2 or part in _STOPWORDS:
                continue
            if "_" not in part and len(part) > 4 and part[-1] in "sx":
                part = part[:-1]
            tokens.append(part)
    return tokens


class BM25Index:
    """BM25 Okapi (k1 = 1.5, b = 0.75), sans dépendance externe."""

    def __init__(self, documents: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs = [tokenize(d) for d in documents]
        self.lengths = [len(d) for d in self.docs]
        self.avgdl = (sum(self.lengths) / len(self.lengths)) if self.docs else 0.0
        self.tf: list[dict[str, int]] = []
        df: dict[str, int] = {}
        for doc in self.docs:
            counts: dict[str, int] = {}
            for token in doc:
                counts[token] = counts.get(token, 0) + 1
            self.tf.append(counts)
            for token in counts:
                df[token] = df.get(token, 0) + 1
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        terms = tokenize(query)
        out = []
        for counts, length in zip(self.tf, self.lengths):
            score = 0.0
            for term in terms:
                f = counts.get(term)
                if f:
                    denom = f + self.k1 * (1 - self.b + self.b * length / (self.avgdl or 1))
                    score += self.idf[term] * f * (self.k1 + 1) / denom
            out.append(score)
        return out


def reciprocal_rank_fusion(rankings: Sequence[Sequence[Candidate]], k: int = 60, top_n: int = 20) -> list[Candidate]:
    """RRF(d) = somme sur les méthodes de 1 / (k + rang(d)). Indépendant des échelles de scores."""
    fused: dict[str, Candidate] = {}
    for ranking in rankings:
        for rank, cand in enumerate(ranking, start=1):
            entry = fused.get(cand.chunk_id)
            if entry is None:
                entry = cand.copy()
                entry.scores["rrf"] = 0.0
                fused[cand.chunk_id] = entry
            else:
                for name, value in cand.scores.items():
                    entry.scores.setdefault(name, value)
            entry.scores["rrf"] += 1.0 / (k + rank)
    return sorted(fused.values(), key=lambda c: c.scores["rrf"], reverse=True)[:top_n]


# --------------------------------------------------------------------------- #
# Reranker
# --------------------------------------------------------------------------- #
class Reranker(Protocol):
    name: str

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]: ...


def quantize_linear_int8(cross_encoder: Any) -> bool:
    """Quantification dynamique int8 des couches Linear (CPU). Renvoie False si impossible (modèle float32 gardé)."""
    try:
        import torch

        target = cross_encoder if isinstance(cross_encoder, torch.nn.Module) else cross_encoder.model
        torch.ao.quantization.quantize_dynamic(target, {torch.nn.Linear}, dtype=torch.qint8, inplace=True)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Quantification int8 du reranker impossible (%s) : modèle float32 gardé", exc)
        return False


class CrossEncoderReranker:
    """Cross-Encoder sentence-transformers (attention croisée question/passage).

    Options du .env : RERANKER_QUANTIZE=1 (int8 sur CPU), RERANKER_MAX_LENGTH (défaut 512).
    """

    def __init__(self, model_name: str = DEFAULT_RERANKER, quantize: bool | None = None,
                 max_length: int | None = None) -> None:
        from sentence_transformers import CrossEncoder

        if quantize is None:
            quantize = os.getenv("RERANKER_QUANTIZE", "0") == "1"
        max_length = max_length or int(os.getenv("RERANKER_MAX_LENGTH", "512"))
        self.model = CrossEncoder(model_name, max_length=max_length, device="cpu" if quantize else None)
        self.quantized = quantize_linear_int8(self.model) if quantize else False
        self.max_length = max_length
        self.name = f"{model_name} (int8)" if self.quantized else model_name

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        return [float(s) for s in self.model.predict(pairs, show_progress_bar=False)]


class OverlapReranker:
    """Faux reranker (recouvrement de mots) : UNIQUEMENT pour les tests hors ligne."""

    name = "overlap"

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        out = []
        for query, passage in pairs:
            q, p = set(tokenize(query)), set(tokenize(passage))
            out.append(len(q & p) / (len(q) or 1))
        return out


class TeiReranker:
    """Cross-Encoder servi par Text Embeddings Inference (TEI) : POST {url}/rerank.

    Même modèle (bge-reranker-base) et même échelle de score que CrossEncoder.predict (sigmoïde du logit),
    donc la calibration de confiance (data/confidence_calibration.json) reste valable.
    """

    def __init__(self, url: str, model_name: str = DEFAULT_RERANKER, timeout: float = 60.0,
                 transport: Any = None) -> None:
        import httpx

        self.url = url.rstrip("/")
        self.name = f"{model_name} (TEI)"
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        scores = [0.0] * len(pairs)
        by_query: dict[str, list[int]] = {}
        for i, (query, _) in enumerate(pairs):
            by_query.setdefault(query, []).append(i)
        for query, all_indices in by_query.items():
            for start in range(0, len(all_indices), 32):  # TEI refuse par défaut plus de 32 textes par requête
                indices = all_indices[start : start + 32]
                resp = self._client.post(f"{self.url}/rerank", json={
                    "query": query, "texts": [pairs[i][1] for i in indices], "raw_scores": False, "truncate": True,
                })
                resp.raise_for_status()
                for item in resp.json():  # TEI renvoie les passages triés par score : on remet l'ordre d'origine
                    scores[indices[int(item["index"])]] = float(item["score"])
        return scores


def load_reranker(spec: str | None = None) -> Reranker:
    """RERANKER_SERVICE_URL défini (ex. http://reranker:80) : reranker appelé par HTTP (TEI), sinon chargé ici."""
    spec = spec or os.getenv("RERANKER_MODEL_NAME") or DEFAULT_RERANKER
    if spec == "overlap":
        return OverlapReranker()
    service_url = os.getenv("RERANKER_SERVICE_URL", "").strip()
    if service_url:
        return TeiReranker(service_url, model_name=spec)
    return CrossEncoderReranker(spec)


# --------------------------------------------------------------------------- #
# LLM (API compatible OpenAI : Mistral, Groq, OpenAI, Ollama)
# --------------------------------------------------------------------------- #
class LLM(Protocol):
    name: str

    def stream(self, messages: list[dict]) -> AsyncIterator[str]: ...


PROVIDERS = {
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", "mistral-small-latest"),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4o-mini"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY", "llama-3.3-70b-versatile"),
    "ollama": ("http://localhost:11434/v1", "", "llama3.1"),
}


def parse_sse_line(line: str) -> str | None:
    """Extrait le texte d'une ligne SSE ``data: {...}`` ; None pour [DONE] ou une ligne vide."""
    if not line.startswith("data:"):
        return None
    data = line[5:].strip()
    if not data or data == "[DONE]":
        return None
    try:
        choice = json.loads(data)["choices"][0]
    except (json.JSONDecodeError, KeyError, IndexError):
        return None
    return (choice.get("delta") or {}).get("content") or None


class QuotaExceededError(RuntimeError):
    """Limite de débit longue (quota par jour ou par heure) : inutile d'attendre dans le script."""


class OpenAICompatibleLLM:
    def __init__(self, base_url: str, api_key: str, model: str, temperature: float = 0.0,
                 max_tokens: int = 500, retries: int = 5) -> None:
        self.base_url, self.api_key, self.model = base_url.rstrip("/"), api_key, model
        self.temperature, self.max_tokens, self.retries = temperature, max_tokens, retries
        self.name = model

    async def stream(self, messages: list[dict]) -> AsyncIterator[str]:
        import httpx

        body = {"model": self.model, "messages": messages, "temperature": self.temperature,
                "max_tokens": self.max_tokens, "stream": True}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        self.waited_s = 0.0   # attente due aux 429, exclue des latences mesurées
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0)) as client:
            for attempt in range(self.retries + 1):
                async with client.stream("POST", f"{self.base_url}/chat/completions", json=body, headers=headers) as resp:
                    if resp.status_code == 429 and attempt < self.retries:
                        wait = float(resp.headers.get("retry-after") or 2 ** (attempt + 1))
                        if wait > 120:
                            raise QuotaExceededError(
                                f"Quota du fournisseur LLM atteint (réessai possible dans {wait / 60:.0f} min). "
                                "Attends, ou change de modèle (LLM_MODEL) : chaque modèle Groq a son propre quota."
                            )
                        logger.warning("Limite de débit du LLM (429) : nouvel essai dans %.0f s", wait)
                        await asyncio.sleep(wait)
                        self.waited_s += wait
                        continue
                    if resp.status_code == 402:
                        raise RuntimeError(
                            "Erreur LLM 402 : aucun forfait actif chez le fournisseur. Pour Mistral, active le "
                            "plan gratuit « Experiment » (console Mistral > Subscription), ou passe à "
                            "LLM_PROVIDER=groq avec une clé GROQ_API_KEY dans le .env."
                        )
                    if resp.status_code >= 400:
                        detail = (await resp.aread()).decode("utf-8", "replace")[:300]
                        raise RuntimeError(f"Erreur LLM {resp.status_code} : {detail}")
                    async for line in resp.aiter_lines():
                        text = parse_sse_line(line)
                        if text:
                            yield text
                    return


def load_llm(provider: str | None = None, model: str | None = None) -> LLM:
    provider = (provider or os.getenv("LLM_PROVIDER") or "mistral").lower()
    if provider not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER inconnu : {provider} (choix : {', '.join(PROVIDERS)})")
    base_url, key_var, default_model = PROVIDERS[provider]
    api_key = os.getenv(key_var, "") if key_var else ""
    if key_var and not api_key:
        raise RuntimeError(f"Clé absente : ajoute {key_var}=... dans le fichier .env (jamais dans Git).")
    return OpenAICompatibleLLM(os.getenv("LLM_BASE_URL") or base_url, api_key,
                               model or os.getenv("LLM_MODEL") or default_model)


# --------------------------------------------------------------------------- #
# Moteur
# --------------------------------------------------------------------------- #
@dataclass
class Retrieval:
    query: str
    dense: list[Candidate]
    sparse: list[Candidate]
    fused: list[Candidate]
    reranked: list[Candidate]
    timings: dict[str, float]


class RAGEngine:
    def __init__(self, client: Any, collection: str, embedder: Embedder, reranker: Reranker,
                 llm: LLM | None = None, *, dense_k: int = 20, sparse_k: int = 20, rrf_k: int = 60,
                 fused_k: int = 20, final_k: int = 5, max_context_tokens: int = 2000) -> None:
        self.client, self.collection = client, collection
        self.embedder, self.reranker, self.llm = embedder, reranker, llm
        self.dense_k, self.sparse_k, self.rrf_k = dense_k, sparse_k, rrf_k
        self.fused_k, self.final_k, self.max_context_tokens = fused_k, final_k, max_context_tokens
        self._corpus: list[Candidate] | None = None
        self._bm25: BM25Index | None = None

    @classmethod
    def from_env(cls, *, url: str | None = None, collection: str | None = None, embedder: str | None = None,
                 reranker: str | None = None, with_llm: bool = True, **kwargs: Any) -> RAGEngine:
        from rag_core.qdrant_store import make_client

        _load_dotenv()
        client = make_client(url)
        kwargs.setdefault("fused_k", int(os.getenv("RERANK_CANDIDATES", "20")))
        return cls(
            client,
            collection or os.getenv("QDRANT_COLLECTION_NAME", "fashionbi_docs"),
            load_embedder(embedder),
            load_reranker(reranker),
            load_llm() if with_llm else None,
            **kwargs,
        )

    # -- index BM25 : construit à partir des points de la collection (mêmes chunks que Qdrant)
    def corpus(self) -> list[Candidate]:
        if self._corpus is None:
            points, offset = [], None
            while True:
                batch, offset = self.client.scroll(self.collection, limit=256, offset=offset,
                                                   with_payload=True, with_vectors=False)
                points.extend(batch)
                if offset is None:
                    break
            if not points:
                raise RuntimeError(f"La collection '{self.collection}' est vide : lance d'abord scripts/ingest.py")
            self._corpus = sorted((Candidate.from_payload(p.payload or {}) for p in points), key=lambda c: c.chunk_id)
            self._bm25 = BM25Index([f"{c.section}\n{c.content}" for c in self._corpus])
            logger.info("Index BM25 prêt : %d chunks", len(self._corpus))
        return self._corpus

    def dense_search(self, query: str, timings: dict[str, float]) -> list[Candidate]:
        t0 = time.perf_counter()
        vector = self.embedder.encode([query])[0]
        t1 = time.perf_counter()
        hits = self.client.search(collection_name=self.collection, query_vector=vector,
                                  limit=self.dense_k, with_payload=True)
        t2 = time.perf_counter()
        timings["encode_ms"] = (t1 - t0) * 1000
        timings["dense_ms"] = (t2 - t1) * 1000
        out = []
        for hit in hits:
            cand = Candidate.from_payload(hit.payload or {})
            cand.scores["cosine"] = float(hit.score)
            out.append(cand)
        return out

    def sparse_search(self, query: str, timings: dict[str, float]) -> list[Candidate]:
        corpus = self.corpus()
        t0 = time.perf_counter()
        scores = self._bm25.scores(query)  # type: ignore[union-attr]
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[: self.sparse_k]
        out = []
        for i in order:
            if scores[i] <= 0:
                break
            cand = corpus[i].copy()
            cand.scores["bm25"] = scores[i]
            out.append(cand)
        timings["sparse_ms"] = (time.perf_counter() - t0) * 1000
        return out

    def rerank(self, query: str, candidates: list[Candidate], timings: dict[str, float]) -> list[Candidate]:
        t0 = time.perf_counter()
        if candidates:
            scores = self.reranker.predict([(query, c.rerank_text) for c in candidates])
            for cand, score in zip(candidates, scores):
                cand.scores["cross"] = float(score)
        ranked = sorted(candidates, key=lambda c: c.scores.get("cross", 0.0), reverse=True)[: self.final_k]
        timings["rerank_ms"] = (time.perf_counter() - t0) * 1000
        return ranked

    def retrieve(self, query: str) -> Retrieval:
        self.corpus()   # construit BM25 une fois, hors chronométrage
        timings: dict[str, float] = {}
        dense = self.dense_search(query, timings)
        sparse = self.sparse_search(query, timings)
        t0 = time.perf_counter()
        fused = reciprocal_rank_fusion([dense, sparse], k=self.rrf_k, top_n=self.fused_k)
        timings["rrf_ms"] = (time.perf_counter() - t0) * 1000
        reranked = self.rerank(query, [c.copy() for c in fused], timings)
        timings["retrieval_ms"] = sum(timings[k] for k in ("encode_ms", "dense_ms", "sparse_ms", "rrf_ms", "rerank_ms"))
        return Retrieval(query, dense, sparse, fused, reranked, timings)

    def build_contexts(self, chunks: list[Candidate]) -> list[str]:
        """Sections parentes dédoublonnées, dans l'ordre du reranker, dans la limite de tokens.

        Si une section complète ne tient plus dans le budget, on envoie seulement le chunk.
        """
        contexts: list[str] = []
        seen: set[str] = set()
        used = 0
        for cand in chunks:
            if cand.parent_id in seen:
                continue
            seen.add(cand.parent_id)
            text = cand.parent_content
            if used + count_tokens(text) > self.max_context_tokens:
                text = f"## {cand.section}\n\n{cand.content}"
                if used + count_tokens(text) > self.max_context_tokens:
                    continue
            contexts.append(text)
            used += count_tokens(text)
        return contexts

    @staticmethod
    def build_messages(query: str, contexts: list[str]) -> list[dict]:
        extracts = "\n\n".join(f"[{i}] {c}" for i, c in enumerate(contexts, start=1)) or "(aucun extrait)"
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Extraits du corpus :\n\n{extracts}\n\nQuestion : {query}"},
        ]

    async def query_rag(self, query: str) -> AsyncIterator[dict]:
        """Générateur asynchrone d'événements : retrieval, token (x N), done."""
        if self.llm is None:
            raise RuntimeError("Aucun LLM configuré (RAGEngine.from_env(with_llm=True)).")
        started = time.perf_counter()
        result = await asyncio.to_thread(self.retrieve, query)
        contexts = self.build_contexts(result.reranked)
        yield {
            "type": "retrieval",
            "chunks": [{"chunk_id": c.chunk_id, "section": c.section, "scores": c.scores} for c in result.reranked],
            "contexts": contexts,
            "timings": dict(result.timings),
        }

        timings = dict(result.timings)
        llm_start = time.perf_counter()
        parts: list[str] = []
        async for text in self.llm.stream(self.build_messages(query, contexts)):
            if not parts:
                waited_ms = getattr(self.llm, "waited_s", 0.0) * 1000   # attentes de quota exclues
                timings["llm_wait_ms"] = waited_ms
                timings["ttft_ms"] = (time.perf_counter() - llm_start) * 1000 - waited_ms
                timings["first_token_e2e_ms"] = (time.perf_counter() - started) * 1000 - waited_ms
            parts.append(text)
            yield {"type": "token", "text": text}
        timings.setdefault("ttft_ms", (time.perf_counter() - llm_start) * 1000)
        timings.setdefault("first_token_e2e_ms", (time.perf_counter() - started) * 1000)
        timings["generation_ms"] = (time.perf_counter() - llm_start) * 1000
        timings["total_ms"] = (time.perf_counter() - started) * 1000
        yield {"type": "done", "answer": "".join(parts).strip(), "contexts": contexts, "timings": timings,
               "chunks": [c.chunk_id for c in result.reranked]}

    async def answer(self, query: str) -> dict:
        """Version non streamée : renvoie l'événement final ``done``."""
        final: dict = {}
        async for event in self.query_rag(query):
            if event["type"] == "done":
                final = event
        return final


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env")


async def query_rag(query: str) -> AsyncIterator[dict]:
    """Raccourci : moteur configuré par le .env."""
    engine = RAGEngine.from_env()
    async for event in engine.query_rag(query):
        yield event


# --------------------------------------------------------------------------- #
# Golden dataset
# --------------------------------------------------------------------------- #
GOLDEN_PATH = ROOT / "data" / "benchmark_golden.json"


def load_golden(path: Path = GOLDEN_PATH) -> list[dict]:
    """Charge les triplets (question, ground_truth_contexts, ground_truth) du golden dataset."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["items"] if isinstance(data, dict) else data


def first_relevant_rank(chunks: Sequence[Candidate], relevant: Sequence[str], k: int = 5) -> int | None:
    """Rang (1..k) du premier chunk pertinent, ou None s'il est absent du Top-k."""
    wanted = set(relevant)
    for rank, cand in enumerate(chunks[:k], start=1):
        if cand.chunk_id in wanted:
            return rank
    return None
