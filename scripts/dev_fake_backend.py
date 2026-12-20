"""Backend FACTICE pour développer le frontend sans LLM, sans Qdrant et sans PostgreSQL.

    python scripts/dev_fake_backend.py          # écoute sur http://127.0.0.1:8000

Sert la VRAIE route /api/v1/chat/stream (même code de traduction SSE), mais avec un faux moteur :
faux extraits, faux scores, fausse requête SQL, réponse écrite d'avance et streamée mot par mot.
Utile pour travailler l'interface quand le quota Groq est épuisé.

/!\\ Rien de ce qu'il affiche n'est un résultat : ne JAMAIS présenter ces chiffres (TTFT, scores...) au prof.
Pour le flash-audit, lancer la vraie API : uvicorn app.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["PRELOAD_RAG"] = "0"

from app import main  # noqa: E402
from app.routers import chat_v1  # noqa: E402
from app.services.text_to_sql import CopilotService  # noqa: E402

CHUNKS = [
    {
        "chunk_id": "glossaire_kpi-s01-c00",
        "doc_id": "glossaire_kpi",
        "section": "Panier moyen (proxy)",
        "parent_id": "glossaire_kpi-s01",
        "content": "[DÉMO] Panier = couple (client, jour) : pas de numéro de commande.",
        "scores": {"cosine": 0.71, "bm25": 6.2, "rrf": 0.0328, "cross": 0.93},
    },
    {
        "chunk_id": "regles_metier-s02-c00",
        "doc_id": "regles_metier",
        "section": "Prix normalisés",
        "parent_id": "regles_metier-s02",
        "content": "[DÉMO] Les prix sont des indices, pas des euros.",
        "scores": {"cosine": 0.55, "bm25": 2.1, "rrf": 0.0310, "cross": 0.74},
    },
    {
        "chunk_id": "dictionnaire_donnees-s03-row02",
        "doc_id": "dictionnaire_donnees",
        "section": "Table fact_sales",
        "parent_id": "dictionnaire_donnees-s03",
        "content": "[DÉMO] fact_sales.price : indice de prix normalisé.",
        "scores": {"cosine": 0.49, "bm25": 1.4, "rrf": 0.0298, "cross": 0.41},
    },
]
CONTEXTS = [
    (
        "## Panier moyen (proxy)\n\n[DÉMO] Panier = couple (client, jour) : pas de numéro de commande.\n"
        "Panier moyen = indice de CA / nombre de paniers."
    ),
    "## Prix normalisés\n\n[DÉMO] Les prix sont des indices, pas des euros.",
    "## Table fact_sales\n\n[DÉMO] fact_sales.price : indice de prix normalisé.",
]
DOC_ANSWER = (
    "[DÉMO] Le panier moyen est un proxy : un panier est le couple (client, jour) car les données n'ont "
    "pas de numéro de commande [1]. Il se calcule en indice de CA, pas en euros, car les prix sont "
    "normalisés [2]. "
) * 3
SQL = (
    "```sql\nSELECT a.colour_group_name, count(*) AS units FROM fact_sales f JOIN dim_article a "
    "USING (article_id) GROUP BY 1 ORDER BY units DESC LIMIT 5\n```"
)
SQL_WEEKS = (
    "```sql\nSELECT d.week_start_date, count(*) AS units, round(sum(f.price), 4) AS indice_ca FROM fact_sales f "
    "JOIN dim_date d USING (date_key) GROUP BY 1 ORDER BY 1 LIMIT 50\n```"
)
SQL_ANSWER = "[DÉMO] Black arrive en tête avec 120 unités, devant White (80) et Dark Blue (64)."


class FakeRetrieve:
    async def __call__(self, question: str) -> dict:
        await asyncio.sleep(0.6)  # simule la recherche hybride + reranking
        return {
            "chunks": CHUNKS,
            "contexts": CONTEXTS,
            "timings": {"encode_ms": 180.0, "dense_ms": 20.0, "sparse_ms": 0.4, "rrf_ms": 0.1, "rerank_ms": 400.0},
        }


class FakeLLM:
    async def stream(self, messages: list[dict]) -> AsyncIterator[str]:
        system = messages[0]["content"]
        question = messages[-1]["content"].lower()
        if system.startswith("Tu traduis"):
            numbers = any(w in question for w in ("plus vendu", "top", "combien", "vend", "semaine"))
            reply = (SQL_WEEKS if "semaine" in question else SQL) if numbers else "AUCUNE_REQUETE"
            await asyncio.sleep(0.3)
            yield reply
            return
        text = SQL_ANSWER if "Requête exécutée" in messages[-1]["content"] else DOC_ANSWER
        await asyncio.sleep(0.25)
        for word in text.split(" "):
            await asyncio.sleep(0.04)
            yield word + " "


class FakeExecutor:
    async def run(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        await asyncio.sleep(0.1)
        if "week_start_date" in sql:
            weeks = [f"2020-{m:02d}-{d:02d}" for m in (6, 7, 8, 9) for d in (1, 8, 15, 22)]
            units = [900 + 40 * i + (120 if i % 4 == 0 else 0) for i in range(len(weeks))]
            return ["week_start_date", "units", "indice_ca"], [
                [w, u, round(u * 0.031, 4)] for w, u in zip(weeks, units)
            ]
        return ["colour_group_name", "units"], [
            ["Black", 120],
            ["White", 80],
            ["Dark Blue", 64],
            ["Light Beige", 40],
            ["Blue", 33],
        ]


SERVICE = CopilotService(FakeRetrieve(), FakeLLM(), FakeExecutor())


async def fake_service() -> CopilotService:
    return SERVICE


async def fake_health() -> dict[str, Any]:
    return {
        "status": "degraded",
        "postgres": "FACTICE",
        "qdrant": "FACTICE",
        "rag_loaded": False,
        "llm_provider": "FACTICE (dev_fake_backend.py)",
    }


main.app.dependency_overrides[chat_v1.get_copilot_service] = fake_service
main.app.dependency_overrides[main.get_service] = fake_service
main.app.router.routes = [r for r in main.app.router.routes if getattr(r, "path", "") != "/health"]
main.app.add_api_route("/health", fake_health, methods=["GET"])

if __name__ == "__main__":
    import uvicorn

    print("*** BACKEND FACTICE : réponses et chiffres inventés, pour développer l'interface uniquement ***")
    uvicorn.run(main.app, host="127.0.0.1", port=int(os.getenv("PORT", "8000")))
