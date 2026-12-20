"""Connexion asynchrone à PostgreSQL (SQLAlchemy 2.0 async + asyncpg).

Deux moteurs :
  - reader_engine : rôle en LECTURE SEULE, le seul utilisé pour exécuter le SQL généré par le LLM ;
  - admin : uniquement pour les scripts de chargement (pas exposé par l'API).

Les identifiants viennent du .env (jamais dans Git).
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine


def _url(user_var: str, password_var: str, default_user: str | None = None) -> URL:
    user = os.getenv(user_var, default_user or "")
    password = os.getenv(password_var)
    if not user or not password or not os.getenv("POSTGRES_DB"):
        raise RuntimeError(f"Définissez {user_var}, {password_var} et POSTGRES_DB dans le .env")
    return URL.create(
        "postgresql+asyncpg",
        username=user,
        password=password,  # URL.create échappe les caractères spéciaux du mot de passe
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5433")),
        database=os.environ["POSTGRES_DB"],
    )


def reader_url() -> URL:
    return _url("POSTGRES_READONLY_USER", "POSTGRES_READONLY_PASSWORD", "retailbi_reader")


@lru_cache(maxsize=1)
def get_reader_engine() -> AsyncEngine:
    return create_async_engine(
        reader_url(),
        pool_size=5,
        max_overflow=5,
        pool_pre_ping=True,
        # garde-fous côté serveur, en plus de ceux posés sur le rôle
        connect_args={
            "server_settings": {
                "default_transaction_read_only": "on",
                "statement_timeout": os.getenv("SQL_STATEMENT_TIMEOUT_MS", "10000"),
                "search_path": "retail",
                "application_name": "retailbi-copilot",
            }
        },
    )


@lru_cache(maxsize=1)
def get_reader_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_reader_engine(), expire_on_commit=False)


async def get_reader_session() -> AsyncIterator[AsyncSession]:
    """Dépendance FastAPI : `session: AsyncSession = Depends(get_reader_session)`."""
    async with get_reader_sessionmaker()() as session:
        yield session
