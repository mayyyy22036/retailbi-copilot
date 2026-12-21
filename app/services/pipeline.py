"""Cache sémantique (US-10) + tracing (US-09) autour de la route POST /api/v1/chat/stream.

Branché par ``scripts/patch_observabilite.py``, qui remplace dans app/routers/chat_v1.py :
    translate(run.stream(body.prompt, body.mode, session_id=body.session_id), body.top_k, tracked)
par :
    observe(run, tracked, body)

Le flux de paquets reste identique pour le frontend (status / sources / sql / rows / token / done / error).
Le paquet ``done`` gagne trois champs facultatifs : ``cache``, ``usage`` et ``trace_id``.

Ce module ne modifie ni text_to_sql.py ni rag_engine.py :
    - il entoure le client LLM d'un compteur de jetons (MeteredLLM) pour CETTE requête ;
    - il enveloppe l'embedder du RAG (MemoEmbedder) pour que la question encodée par le cache ne soit pas
      ré-encodée par la recherche dense ;
    - après une réponse servie par le cache, il remet dans la mémoire de conversation le tour enregistré à
      l'origine (requête, résultat, période, plan...), pour que « et par mois ? » marche pareil.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import logging
import os
import pickle
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from app.services.observability import (
    LLMUsage,
    MeteredLLM,
    Trace,
    TraceRecorder,
    fill_usage,
    new_trace_id,
    steps_from_timings,
)
from app.services.semantic_cache import CacheConfig, Lookup, MemoEmbedder, MemoryBackend, RedisBackend, SemanticCache

logger = logging.getLogger("retailbi.pipeline")

FINGERPRINT_SQL = "SELECT max(date_key) AS last_key, count(*) AS n FROM fact_sales"


@dataclass
class Observability:
    recorder: TraceRecorder
    cache: SemanticCache | None


_STATE: dict[str, Observability] = {}
_LOCK = asyncio.Lock()
_BACKGROUND: set[asyncio.Task[Any]] = set()


def reset_observability(obs: Observability | None = None) -> None:
    """Tests : remplace l'état global (cache en mémoire, enregistreur sans fichier)."""
    _STATE.clear()
    if obs is not None:
        _STATE["obs"] = obs


def current() -> Observability | None:
    return _STATE.get("obs")


def _rag_engine() -> Any:
    try:
        from app.main import state

        return state.engine
    except Exception:  # noqa: BLE001
        return None


def install_memo_embedder(engine: Any) -> MemoEmbedder | None:
    embedder = getattr(engine, "embedder", None)
    if embedder is None:
        return None
    if not isinstance(embedder, MemoEmbedder):
        embedder = MemoEmbedder(embedder)
        engine.embedder = embedder
    return embedder


async def data_fingerprint(executor: Any) -> str:
    """max(date_key) + nombre de ventes : recharger la base change l'espace de noms du cache (= cache vidé)."""
    if type(executor).__name__ != "ReaderExecutor":
        return "na"
    try:
        _, rows = await asyncio.wait_for(executor.run(FINGERPRINT_SQL), timeout=5)
        return f"{rows[0][0]}-{rows[0][1]}"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Empreinte des données illisible (%s) : cache sans empreinte", type(exc).__name__)
        return "na"


def build_backend() -> Any:
    kind = os.getenv("CACHE_BACKEND", "redis").lower()
    if kind == "memory":
        return MemoryBackend()
    return RedisBackend.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:6380/0"))


async def get_observability(run: Any = None) -> Observability:
    obs = _STATE.get("obs")
    if obs is not None:
        if obs.cache is not None and obs.cache.embed is None:
            embedder = install_memo_embedder(_rag_engine())
            if embedder is not None:
                obs.cache.embed = embedder.encode_one
        return obs
    async with _LOCK:
        obs = _STATE.get("obs")
        if obs is not None:
            return obs
        recorder = TraceRecorder.from_env()
        cache: SemanticCache | None = None
        config = CacheConfig.from_env()
        if os.getenv("PYTEST_CURRENT_TEST") and os.getenv("OBSERVABILITY_IN_TESTS") != "1":
            # Règle du cours : aucun vrai Redis pendant les tests, et pas de cache partagé d'un test à l'autre.
            recorder.path, recorder.exporter, config.enabled = None, None, False
        if config.enabled:
            try:
                embedder = install_memo_embedder(_rag_engine())
                fingerprint = await data_fingerprint(getattr(run, "executor", None))
                cache = SemanticCache(
                    build_backend(), config, embedder.encode_one if embedder else None, data_fingerprint=fingerprint
                )
                logger.info("Cache sémantique actif (%s, seuil %.2f)", type(cache.backend).__name__, config.threshold)
            except Exception as exc:  # noqa: BLE001 - paquet redis absent, URL invalide...
                logger.warning("Cache sémantique désactivé : %s", exc)
        obs = Observability(recorder, cache)
        _STATE["obs"] = obs
        return obs


# --------------------------------------------------------------------------- #
# Questions de suivi : jamais servies par le cache (elles dépendent de la conversation)
# --------------------------------------------------------------------------- #
_FOLLOWUP_FALLBACK = re.compile(
    r"^\s*(et|meme chose|pareil|idem|maintenant|plutot|refais|et si)\b|\b(ces|ce|cet|cette) (resultats?|chiffres?|"
    r"donnees|tableau|classement|graphique)\b|\bprecedent|\banalys",
    re.IGNORECASE,
)


def _conversation() -> Any:
    try:
        from app.services import conversation

        return conversation
    except Exception:  # noqa: BLE001
        return None


def current_turn(session_id: str | None) -> Any:
    conv = _conversation()
    if conv is None or not hasattr(conv, "STORE"):
        return None
    try:
        return conv.STORE.get(session_id)
    except Exception:  # noqa: BLE001
        return None


def bypass_reason(question: str, session_id: str | None, mode: str) -> str | None:
    from app.services.semantic_cache import ascii_fold

    conv = _conversation()
    folded = ascii_fold(question)
    if conv is None:
        return "question de suivi" if _FOLLOWUP_FALLBACK.search(folded) else None
    try:
        if conv.refers_to_previous(question):
            return "fait référence à la réponse précédente"
        if (
            mode != "doc"
            and current_turn(session_id) is not None
            and (conv.is_analysis_request(question) or conv.is_elliptic_followup(question))
        ):
            return "question de suivi"
    except Exception:  # noqa: BLE001
        return "question de suivi" if _FOLLOWUP_FALLBACK.search(folded) else None
    return None


def pack_turn(turn: Any) -> str | None:
    try:
        return base64.b64encode(pickle.dumps(turn)).decode("ascii")
    except Exception as exc:  # noqa: BLE001
        logger.info("Tour de conversation non sérialisable (%s) : réponse non mise en cache", exc)
        return None


def restore_turn(entry: dict[str, Any], session_id: str | None, question: str) -> bool:
    """Remet en mémoire de conversation le tour d'origine. False = impossible -> on traite comme une absence."""
    packed = entry.get("turn")
    if not packed:
        return True  # réponse documentaire : la conversation n'avait pas changé
    conv = _conversation()
    if conv is None:
        return False
    try:
        turn = pickle.loads(base64.b64decode(packed))  # noqa: S301 - écrit par cette API dans un Redis local
        if dataclasses.is_dataclass(turn) and not isinstance(turn, type):
            names = {f.name for f in dataclasses.fields(turn)}
            changes: dict[str, Any] = {"question": question} if "question" in names else {}
            if "at" in names:
                changes["at"] = time.time()  # sinon la mémoire de conversation le croirait périmé
            turn = dataclasses.replace(turn, **changes)
        conv.STORE.put(session_id, turn)
    except Exception as exc:  # noqa: BLE001 - Turn a changé de forme depuis l'écriture
        logger.info("Tour en cache illisible (%s) : réponse recalculée", exc)
        return False
    return True


# --------------------------------------------------------------------------- #
# Flux observé
# --------------------------------------------------------------------------- #
def _attach_meter(run: Any, tracked: Any, usage: list[LLMUsage]) -> None:
    if tracked is not None and hasattr(tracked, "inner"):
        tracked.inner = MeteredLLM(tracked.inner, usage)
    elif hasattr(run, "llm"):
        run.llm = MeteredLLM(run.llm, usage)


def _spawn(coro: Any) -> None:
    task = asyncio.get_running_loop().create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


async def drain_background() -> None:
    """Tests : attend la fin des écritures en cache lancées en tâche de fond."""
    if _BACKGROUND:
        await asyncio.gather(*list(_BACKGROUND), return_exceptions=True)


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


async def _replay(lookup: Lookup, trace: Trace, t0: float) -> AsyncIterator[dict[str, Any]]:
    hit = lookup.hit
    assert hit is not None
    entry = hit.entry
    label = "identique" if hit.kind == "exact" else f"similarité {hit.similarity:.2f}".replace(".", ",")
    yield {
        "type": "status",
        "step": "searching",
        "message": f"Question déjà traitée ({label}) : réponse reprise du cache.",
    }
    for packet in entry.get("packets", []):
        if packet.get("type") == "token" and trace.ttft_ms is None:
            trace.ttft_ms = _ms(t0)
        yield packet
    trace.total_ms = _ms(t0)
    trace.answer_kind = entry.get("answer_kind")
    trace.answer = str(entry.get("answer") or "")
    trace.sql = entry.get("sql")
    trace.row_count = entry.get("row_count")
    trace.cache = hit.info()
    trace.steps = {"cache_lookup": round(max(lookup.lookup_ms - lookup.embed_ms, 0.0), 1)}
    if lookup.embed_ms:
        trace.steps["embedding"] = round(lookup.embed_ms, 1)
    yield {
        "type": "done",
        "total_latency_ms": trace.total_ms,
        "ttft_ms": trace.ttft_ms,
        "answer_kind": entry.get("answer_kind", "doc"),
        "average_confidence": entry.get("average_confidence"),
        "timings": {
            "cache_lookup_ms": lookup.lookup_ms,
            "cache_embed_ms": lookup.embed_ms,
            "ttft_ms": trace.ttft_ms,
            "total_ms": trace.total_ms,
        },
        "cache": trace.cache,
        "usage": trace.usage(),
        "trace_id": trace.trace_id,
    }


async def observe(run: Any, tracked: Any, body: Any) -> AsyncIterator[dict[str, Any]]:
    from app.routers.chat_v1 import translate  # import tardif : chat_v1 importe ce module

    question = str(body.prompt)
    mode = str(getattr(body, "mode", "auto") or "auto")
    session_id = getattr(body, "session_id", None)
    top_k = int(getattr(body, "top_k", 5) or 5)
    t0 = time.perf_counter()
    obs = await get_observability(run)
    trace = Trace(new_trace_id(), time.time(), question, mode, session_id)
    recorded = False

    def finish(status: str | None = None) -> None:
        nonlocal recorded
        if recorded:
            return
        recorded = True
        if status:
            trace.status = status
        if trace.total_ms is None:
            trace.total_ms = _ms(t0)
        obs.recorder.record(trace)

    cache = obs.cache
    lookup: Lookup | None = None
    bypass = bypass_reason(question, session_id, mode) if cache is not None else None
    try:
        # 1. Cache
        if cache is not None and cache.available:
            if bypass:
                cache.stats.bypassed += 1
            else:
                lookup = await cache.lookup(question, mode)
                if lookup.hit is not None and restore_turn(lookup.hit.entry, session_id, question):
                    async for packet in _replay(lookup, trace, t0):
                        yield packet
                    finish()
                    return
        # 2. Chaîne complète, chronométrée
        usage: list[LLMUsage] = []
        _attach_meter(run, tracked, usage)
        raw: dict[str, Any] = {}
        before = current_turn(session_id)

        async def tap(events: AsyncIterator[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
            async for event in events:
                kind = event.get("type")
                if kind == "retrieval":
                    raw["retrieval"] = dict(event.get("timings") or {})
                elif kind == "sql":
                    raw["sql"] = event.get("sql")
                elif kind == "rows":
                    raw["row_count"] = event.get("row_count", len(event.get("rows") or []))
                elif kind == "done":
                    raw["done"] = event
                elif kind == "error":
                    raw["error"] = event
                yield event

        kwargs = {"session_id": session_id} if hasattr(body, "session_id") else {}
        packets: list[dict[str, Any]] = []
        answer_parts: list[str] = []
        token_slot: int | None = None
        avg_confidence: Any = None
        async for packet in translate(tap(run.stream(question, mode, **kwargs)), top_k, tracked):
            kind = packet.get("type")
            if kind == "token":
                if trace.ttft_ms is None:
                    trace.ttft_ms = _ms(t0)
                answer_parts.append(str(packet.get("content") or ""))
                if token_slot is None:
                    token_slot = len(packets)
                    packets.append({"type": "token", "content": ""})
            elif kind == "error":
                trace.status = "error"
                trace.error_stage = str(packet.get("stage") or "inconnu")
            elif kind == "done":
                done_event = raw.get("done") or {}
                timings = dict(done_event.get("timings") or {})
                trace.steps = steps_from_timings(
                    raw.get("retrieval") or {},
                    timings,
                    usage,
                    lookup.lookup_ms if lookup else None,
                    lookup.embed_ms if lookup else None,
                )
                fill_usage(trace, usage)
                trace.answer_kind = str(packet.get("answer_kind") or done_event.get("kind") or "doc")
                trace.answer = "".join(answer_parts)
                trace.sql = raw.get("sql") or done_event.get("sql")
                trace.row_count = raw.get("row_count")
                trace.total_ms = _ms(t0)
                trace.extra = {k: done_event.get(k) for k in ("followup", "engine", "period") if done_event.get(k)}
                trace.cache = {
                    "hit": False,
                    "lookup_ms": lookup.lookup_ms if lookup else None,
                    "best_similarity": round(lookup.best_similarity, 4)
                    if lookup and lookup.best_similarity is not None
                    else None,
                    "bypass": bypass,
                    "enabled": cache is not None and cache.available,
                }
                avg_confidence = packet.get("average_confidence")
                packet = dict(packet)
                packet["ttft_ms"] = trace.ttft_ms
                packet["total_latency_ms"] = trace.total_ms
                packet["timings"] = {
                    **dict(packet.get("timings") or {}),
                    "steps": trace.steps,
                    **({"cache_lookup_ms": lookup.lookup_ms, "cache_embed_ms": lookup.embed_ms} if lookup else {}),
                }
                packet["cache"] = trace.cache
                packet["usage"] = trace.usage()
                packet["trace_id"] = trace.trace_id
                yield packet
                continue
            elif kind != "status":
                packets.append(packet)
            yield packet
        finish()
        # 3. Mise en cache (en tâche de fond : n'allonge pas la réponse)
        done_event = raw.get("done") or {}
        answer = "".join(answer_parts).strip()
        cacheable = (
            cache is not None
            and bypass is None
            and trace.status == "ok"
            and done_event
            and answer
            and not (done_event.get("timings") or {}).get("answer_fallback")
            and not done_event.get("followup")
        )
        if cacheable and cache is not None:
            after = current_turn(session_id)
            turn = pack_turn(after) if after is not None and after is not before else ""
            if turn is None:
                return
            if token_slot is not None:
                packets[token_slot] = {"type": "token", "content": "".join(answer_parts)}
            payload = {
                "packets": packets,
                "answer": answer,
                "answer_kind": trace.answer_kind,
                "average_confidence": avg_confidence,
                "sql": trace.sql,
                "row_count": trace.row_count,
                "turn": turn,
            }
            _spawn(cache.store(question, mode, payload, lookup.vector if lookup else None))
    except (GeneratorExit, asyncio.CancelledError):
        finish("cancelled")  # bouton Stop
        raise
    except Exception:
        finish("error")
        raise
    finally:
        finish()
