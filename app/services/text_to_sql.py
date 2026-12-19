"""Text-to-SQL de RetailBI-Copilot : question -> contexte RAG -> SQL -> validation -> exécution -> réponse.

Le service produit une suite d'événements (diffusés en SSE par l'API) :
  retrieval -> sql -> rows -> token (x N) -> done      (question chiffrée)
  retrieval -> token (x N) -> done                     (question de définition : réponse RAG seule)
  ... -> error                                         (SQL refusé deux fois, base indisponible, LLM en erreur)

Tout est injectable (retrieve, llm, executor) : les tests remplacent le LLM et la base par des faux.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any, Protocol

from app.services.schema_catalog import schema_prompt
from app.services.sql_guard import DEFAULT_MAX_ROWS, SQLValidationError, ValidatedSQL, validate_sql

NO_SQL = "AUCUNE_REQUETE"
NO_ANSWER = "Le corpus ne permet pas de conclure."
MAX_ROWS_TO_LLM = 30
MAX_ATTEMPTS = 2  # 1 essai + 1 correction si le SQL est refusé ou échoue


class LLM(Protocol):
    def stream(self, messages: list[dict]) -> AsyncIterator[str]: ...


class SQLExecutor(Protocol):
    async def run(self, sql: str) -> tuple[list[str], list[list[Any]]]: ...


RetrieveFn = Callable[[str], Awaitable[dict]]
"""Renvoie {"chunks": [{"chunk_id", "section", "scores"}], "contexts": [str], "timings": {...}}."""


SQL_SYSTEM_PROMPT = f"""Tu traduis des questions de category managers en UNE requête SQL PostgreSQL.

{schema_prompt()}

Consignes :
1. Réponds UNIQUEMENT par la requête, dans un bloc ```sql ... ```, sans explication.
2. Une seule requête SELECT (WITH autorisé). Jamais INSERT, UPDATE, DELETE, DDL ni fonction système.
3. Utilise SEULEMENT les tables et colonnes ci-dessus. Les extraits du corpus peuvent citer les colonnes des
   fichiers CSV d'origine (customer_id, t_dat, sales_channel_id...) : elles N'EXISTENT PAS dans la base.
4. Mets toujours un ORDER BY pertinent et un LIMIT (50 au plus sauf demande contraire).
5. Donne des noms de colonnes clairs (AS units, AS indice_ca, ...). Arrondis les ratios avec round(..., 4).
6. Si la question ne demande aucun chiffre tiré des données (définition, méthode, question hors sujet) ou si
   l'indicateur n'est pas calculable (marge brute, taux de retour), réponds exactement : {NO_SQL}"""

ANSWER_SYSTEM_PROMPT = """Tu es RetailBI-Copilot. Tu réponds à une category manager à partir du RÉSULTAT d'une
requête SQL exécutée sur la base.
Règles strictes :
1. N'utilise que les chiffres présents dans le résultat. N'invente aucun chiffre, aucune cause, aucune tendance.
2. Les prix sont des indices normalisés, pas des euros : parle d'« indice de CA ».
3. Si la requête utilise fact_stock, précise que le stock est synthétique.
4. Les canaux 1 et 2 ne sont pas documentés : ne les appelle jamais boutique ou en ligne.
5. Si le résultat est vide, dis-le simplement.
6. Réponds en français, en 4 phrases maximum, en citant les chiffres clés."""

DOC_SYSTEM_PROMPT = f"""Tu es RetailBI-Copilot. Réponds uniquement à partir des extraits numérotés.
Si les extraits ne parlent pas du sujet, réponds seulement : « {NO_ANSWER} ».
Si un extrait dit qu'un indicateur n'est pas calculable, dis-le et donne la raison écrite.
Termine chaque phrase par sa source entre crochets, par exemple [1]. Français, 3 phrases maximum."""


# --------------------------------------------------------------------------- #
# Fonctions pures
# --------------------------------------------------------------------------- #
_FENCE_RE = re.compile(r"```(?:sql)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def extract_sql(text: str) -> str | None:
    """Extrait la requête de la réponse du LLM ; None si le LLM dit qu'aucune requête n'est utile."""
    if NO_SQL in (text or ""):
        return None
    match = _FENCE_RE.search(text or "")
    sql = (match.group(1) if match else text or "").strip()
    return sql or None


def to_jsonable(value: Any) -> Any:
    """Valeurs PostgreSQL -> JSON (Decimal, dates)."""
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "<binaire>"
    return value


def format_extracts(contexts: Sequence[str]) -> str:
    return "\n\n".join(f"[{i}] {c}" for i, c in enumerate(contexts, start=1)) or "(aucun extrait)"


def build_sql_messages(
    question: str, contexts: Sequence[str], previous: str | None = None, error: str | None = None
) -> list[dict]:
    user = f"Extraits du corpus (définitions de KPI) :\n\n{format_extracts(contexts)}\n\nQuestion : {question}"
    messages = [{"role": "system", "content": SQL_SYSTEM_PROMPT}, {"role": "user", "content": user}]
    if previous is not None:
        messages.append({"role": "assistant", "content": f"```sql\n{previous}\n```"})
        messages.append(
            {
                "role": "user",
                "content": f"Cette requête a été refusée : {error}\nCorrige-la en respectant les consignes.",
            }
        )
    return messages


def build_answer_messages(
    question: str, sql: str, columns: Sequence[str], rows: Sequence[Sequence[Any]], total_rows: int
) -> list[dict]:
    shown = [dict(zip(columns, r)) for r in rows[:MAX_ROWS_TO_LLM]]
    note = f" (les {MAX_ROWS_TO_LLM} premières sur {total_rows})" if total_rows > MAX_ROWS_TO_LLM else ""
    user = (
        f"Question : {question}\n\nRequête exécutée :\n{sql}\n\n"
        f"Résultat{note} :\n{json.dumps(shown, ensure_ascii=False, default=str)}"
    )
    return [{"role": "system", "content": ANSWER_SYSTEM_PROMPT}, {"role": "user", "content": user}]


def build_doc_messages(question: str, contexts: Sequence[str]) -> list[dict]:
    return [
        {"role": "system", "content": DOC_SYSTEM_PROMPT},
        {"role": "user", "content": f"Extraits du corpus :\n\n{format_extracts(contexts)}\n\nQuestion : {question}"},
    ]


async def collect(llm: LLM, messages: list[dict]) -> str:
    return "".join([part async for part in llm.stream(messages)])


# --------------------------------------------------------------------------- #
# Exécution réelle (rôle en lecture seule)
# --------------------------------------------------------------------------- #
class ReaderExecutor:
    """Exécute le SQL validé avec le rôle retailbi_reader (SQLAlchemy 2.0 async + asyncpg)."""

    def __init__(self, max_rows: int = DEFAULT_MAX_ROWS) -> None:
        self.max_rows = max_rows

    async def run(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        from sqlalchemy import text

        from app.db.database import get_reader_sessionmaker

        async with get_reader_sessionmaker()() as session, session.begin():
            await session.execute(text("SET TRANSACTION READ ONLY"))
            result = await session.execute(text(sql))
            columns = list(result.keys())
            rows = [[to_jsonable(v) for v in row] for row in result.fetchmany(self.max_rows)]
        return columns, rows


# --------------------------------------------------------------------------- #
# Service
# --------------------------------------------------------------------------- #
class CopilotService:
    def __init__(
        self, retrieve: RetrieveFn, llm: LLM, executor: SQLExecutor, *, max_rows: int = DEFAULT_MAX_ROWS
    ) -> None:
        self.retrieve, self.llm, self.executor, self.max_rows = retrieve, llm, executor, max_rows

    async def stream(self, question: str, mode: str = "auto") -> AsyncIterator[dict]:
        started = time.perf_counter()
        timings: dict[str, float] = {}

        def lap(name: str, t0: float) -> None:
            timings[name] = round((time.perf_counter() - t0) * 1000, 1)

        # 1. Contexte RAG (définitions de KPI, règles métier)
        t0 = time.perf_counter()
        try:
            retrieval = await self.retrieve(question)
        except Exception as exc:  # noqa: BLE001
            yield {"type": "error", "stage": "retrieval", "message": f"Recherche documentaire impossible : {exc}"}
            return
        lap("retrieval_ms", t0)
        contexts = list(retrieval.get("contexts", []))
        yield {
            "type": "retrieval",
            "chunks": retrieval.get("chunks", []),
            "contexts": contexts,
            "timings": retrieval.get("timings", {}),
        }

        # 2. Génération + validation du SQL (une correction autorisée)
        validated: ValidatedSQL | None = None
        columns: list[str] = []
        rows: list[list[Any]] = []
        if mode != "doc":
            previous = error = None
            no_sql = False
            t0 = time.perf_counter()
            for attempt in range(1, MAX_ATTEMPTS + 1):
                try:
                    raw = await collect(self.llm, build_sql_messages(question, contexts, previous, error))
                except Exception as exc:  # noqa: BLE001
                    yield {"type": "error", "stage": "llm", "message": f"LLM indisponible : {exc}"}
                    return
                sql = extract_sql(raw)
                if sql is None:
                    no_sql = True
                    break  # question de définition : réponse documentaire
                try:
                    validated = validate_sql(sql, self.max_rows)
                except SQLValidationError as exc:
                    yield {"type": "sql_rejected", "attempt": attempt, "sql": sql, "reason": str(exc)}
                    previous, error = sql, str(exc)
                    continue
                # 3. Exécution en lecture seule
                t1 = time.perf_counter()
                try:
                    columns, rows = await self.executor.run(validated.sql)
                except Exception as exc:  # noqa: BLE001
                    root = getattr(exc, "orig", None) or exc.__cause__ or exc
                    if isinstance(exc, (OSError, asyncio.TimeoutError)) or isinstance(root, OSError):
                        yield {
                            "type": "error",
                            "stage": "database",
                            "message": f"Base PostgreSQL injoignable : {type(root).__name__}",
                        }
                        return
                    reason = (str(root).splitlines() or [""])[0][:300]
                    yield {
                        "type": "sql_rejected",
                        "attempt": attempt,
                        "sql": validated.sql,
                        "reason": f"Erreur PostgreSQL : {reason}",
                    }
                    previous, error, validated = validated.sql, f"Erreur PostgreSQL : {reason}", None
                    continue
                lap("sql_exec_ms", t1)
                break
            lap("sql_total_ms", t0)
            if validated is None and previous is not None and not no_sql:
                yield {"type": "error", "stage": "sql", "message": f"Impossible d'écrire une requête valide : {error}"}
                return
            if mode == "sql" and validated is None:
                yield {
                    "type": "error",
                    "stage": "sql",
                    "message": "Cette question ne demande pas de chiffre tiré des données.",
                }
                return

        if validated is not None:
            yield {
                "type": "sql",
                "sql": validated.sql,
                "tables": validated.tables,
                "limit": validated.limit,
                "limit_added": validated.limit_added,
            }
            yield {
                "type": "rows",
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "synthetic": "fact_stock" in validated.tables,
            }
            messages = build_answer_messages(question, validated.sql, columns, rows, len(rows))
        else:
            messages = build_doc_messages(question, contexts)

        # 4. Réponse en streaming
        t0 = time.perf_counter()
        parts: list[str] = []
        try:
            async for token in self.llm.stream(messages):
                if not parts:
                    timings["ttft_ms"] = round((time.perf_counter() - started) * 1000, 1)
                parts.append(token)
                yield {"type": "token", "text": token}
        except Exception as exc:  # noqa: BLE001
            yield {"type": "error", "stage": "llm", "message": f"LLM indisponible : {exc}"}
            return
        lap("answer_ms", t0)
        timings["total_ms"] = round((time.perf_counter() - started) * 1000, 1)
        yield {
            "type": "done",
            "answer": "".join(parts).strip(),
            "kind": "sql" if validated else "doc",
            "sql": validated.sql if validated else None,
            "timings": timings,
        }


def make_rag_retrieve(engine: Any) -> RetrieveFn:
    """Adapte le RAGEngine de la S3 (synchrone, lourd) en fonction asynchrone non bloquante."""

    async def retrieve(question: str) -> dict:
        result = await asyncio.to_thread(engine.retrieve, question)
        return {
            "chunks": [
                {
                    "chunk_id": c.chunk_id,
                    "doc_id": c.doc_id,
                    "section": c.section,
                    "parent_id": getattr(c, "parent_id", None),
                    "content": c.content,
                    "scores": {k: round(v, 4) for k, v in c.scores.items()},
                }
                for c in result.reranked
            ],
            "contexts": engine.build_contexts(result.reranked),
            "timings": {k: round(v, 1) for k, v in result.timings.items()},
        }

    return retrieve
