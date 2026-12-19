"""Faux LLM et faux contexte RAG pour les tests de la S4 (aucun appel réseau, aucun vrai LLM)."""

from __future__ import annotations

from collections.abc import AsyncIterator


class ScriptedLLM:
    """Renvoie, appel après appel, les réponses prévues ; découpe chaque réponse en petits morceaux (streaming)."""

    name = "faux-llm"

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    async def stream(self, messages: list[dict]) -> AsyncIterator[str]:
        self.calls.append(messages)
        reply = self.replies.pop(0)
        for i in range(0, len(reply), 7):
            yield reply[i:i + 7]


class FailingLLM:
    name = "llm-en-panne"

    async def stream(self, messages: list[dict]) -> AsyncIterator[str]:
        raise RuntimeError("Erreur LLM 429 : quota")
        yield ""  # pragma: no cover


async def fake_retrieve(question: str) -> dict:
    return {
        "chunks": [{"chunk_id": "glossaire_kpi-s01-c00", "section": "Panier moyen (proxy)",
                    "scores": {"cross": 0.91}}],
        "contexts": ["## Panier moyen (proxy)\n\nPanier = couple (client, jour)."],
        "timings": {"retrieval_ms": 12.0},
    }


def LLMCopilot(*args, **kwargs):
    """CopilotService dont le SQL est TOUJOURS écrit par le LLM (tests du chemin LLM : corrections, refus...)."""
    from app.services.text_to_sql import CopilotService

    kwargs.setdefault("planner", False)
    return CopilotService(*args, **kwargs)
