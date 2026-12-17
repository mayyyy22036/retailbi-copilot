"""Séance 6 : preuve que la suite est hermétique (aucun appel réseau, aucune clé LLM disponible)."""

from __future__ import annotations

import os
import socket

import pytest
from conftest import LLM_KEY_VARS, NetworkBlockedError


def test_internet_is_blocked_during_tests() -> None:
    with pytest.raises(NetworkBlockedError):
        socket.create_connection(("api.groq.com", 443), timeout=1)
    with socket.socket() as sock, pytest.raises(NetworkBlockedError):
        sock.connect(("1.1.1.1", 443))


def test_no_llm_api_key_is_visible() -> None:
    assert not [var for var in LLM_KEY_VARS if os.getenv(var)]


def test_heavy_rag_engine_is_not_preloaded() -> None:
    from app import main

    assert os.environ["PRELOAD_RAG"] == "0"
    assert main.state.engine is None  # bge-m3 et le reranker ne sont jamais chargés par les tests
