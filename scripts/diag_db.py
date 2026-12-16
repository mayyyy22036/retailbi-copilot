"""Diagnostic de connexion PostgreSQL SANS afficher aucun mot de passe.

    python scripts/diag_db.py
"""

from __future__ import annotations

import asyncio
import os
import socket
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
SECRETS = ("POSTGRES_PASSWORD", "POSTGRES_READONLY_PASSWORD")
KEYS = ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_DB", "POSTGRES_READONLY_USER") + SECRETS


def describe_secret(value: str | None) -> str:
    if not value:
        return "ABSENT"
    notes = [f"{len(value)} caractères"]
    if value != value.strip():
        notes.append("ESPACES au début ou à la fin")
    if value[0] in "\"'" or value[-1] in "\"'":
        notes.append("GUILLEMETS gardés dans la valeur")
    if "#" in value or "$" in value:
        notes.append("contient # ou $ (lus différemment par Docker)")
    return ", ".join(notes)


async def try_connect(host: str, port: int, user: str, password: str, db: str) -> None:
    import asyncpg

    try:
        conn = await asyncpg.connect(host=host, port=port, user=user, password=password, database=db, timeout=5)
    except Exception as exc:  # noqa: BLE001
        print(f"  Connexion {user}@{host}:{port}/{db} : ÉCHEC -> {type(exc).__name__}: {exc}")
        return
    version = await conn.fetchval("SELECT version()")
    print(f"  Connexion {user}@{host}:{port}/{db} : OK -> {version[:40]}")
    await conn.close()


def main() -> None:
    env_file = ROOT / ".env"
    print(f"Fichier .env : {env_file} ({'trouvé' if env_file.exists() else 'INTROUVABLE'})\n")
    file_vals = dotenv_values(env_file)

    print("Valeurs lues dans .env :")
    for k in KEYS:
        v = file_vals.get(k)
        shown = describe_secret(v) if k in SECRETS else (v if v is not None else "ABSENT")
        print(f"  {k:<27} {shown}")

    print("\nVariables Windows qui MASQUENT le .env (Python garde celles-ci en priorité) :")
    found = False
    for k in KEYS:
        if k in os.environ and os.environ[k] != file_vals.get(k):
            print(f"  {k} est défini dans Windows/PowerShell avec une AUTRE valeur")
            found = True
    if not found:
        print("  aucune")

    host = file_vals.get("POSTGRES_HOST") or "127.0.0.1"
    port = int(file_vals.get("POSTGRES_PORT") or 5433)
    with socket.socket() as s:
        s.settimeout(3)
        ok = s.connect_ex((host, port)) == 0
    print(f"\nPort {host}:{port} : {'ouvert' if ok else 'FERMÉ (rien n écoute)'}")

    print("\nEssais de connexion avec les valeurs du .env :")
    user = file_vals.get("POSTGRES_USER") or ""
    pwd = file_vals.get("POSTGRES_PASSWORD") or ""
    db = file_vals.get("POSTGRES_DB") or "postgres"
    asyncio.run(try_connect(host, port, user, pwd, db))
    if port != 5433:
        asyncio.run(try_connect(host, 5433, user, pwd, db))


if __name__ == "__main__":
    main()
