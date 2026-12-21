"""Copie les données de la pile Docker Compose vers le cluster Kubernetes (une seule fois, après kubectl apply).

    python k8s/seed_cluster.py

1. PostgreSQL : rôle lecture seule (retailbi_reader) créé dans le pod db-0, puis
   pg_dump (conteneur db du compose) -> pg_restore (pod db-0), en flux binaire direct : aucun fichier,
   aucun souci d'encodage PowerShell, aucun mot de passe en ligne de commande.
2. Qdrant : instantané (snapshot) de la collection dans le Qdrant du compose, envoyé au Qdrant du cluster
   via « kubectl port-forward ». Les chunk_id restent identiques : le golden reste aligné.

Pré-requis : la pile compose tourne (db et qdrant « healthy »), les pods db-0 et qdrant-0 sont prêts,
le .env est à la racine du dépôt. Rejouable : la restauration remplace le schéma et la collection.
Options --target-exec / --qdrant-target-url : viser autre chose que le cluster (tests, autre base).
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shlex
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def log(msg: str) -> None:
    print(f"[seed] {msg}", flush=True)


def load_env() -> None:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=True)


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def sql_ident(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def readonly_role_sql(user: str, password: str, database: str) -> str:
    """Même rôle que scripts/load_star.py (create_readonly_role), créé AVANT la restauration des droits."""
    u, db = sql_ident(user), sql_ident(database)
    return f"""
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {sql_literal(user)}) THEN
    CREATE ROLE {u} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
  END IF;
END $$;
ALTER ROLE {u} WITH LOGIN PASSWORD {sql_literal(password)};
GRANT CONNECT ON DATABASE {db} TO {u};
REVOKE CREATE ON SCHEMA public FROM {u};
ALTER ROLE {u} SET default_transaction_read_only = on;
ALTER ROLE {u} SET statement_timeout = '10s';
ALTER ROLE {u} SET search_path = retail;
"""


def compose(*args: str) -> list[str]:
    return ["docker", "compose", "-f", str(ROOT / "docker-compose.prod.yml"), *args]


def seed_postgres(target_exec: list[str]) -> None:
    user, database = os.environ["POSTGRES_USER"], os.environ["POSTGRES_DB"]
    ro_user = os.getenv("POSTGRES_READONLY_USER", "retailbi_reader")
    ro_password = os.environ["POSTGRES_READONLY_PASSWORD"]

    log(f"PostgreSQL : rôle lecture seule « {ro_user} »")
    subprocess.run(
        [*target_exec, "psql", "-v", "ON_ERROR_STOP=1", "-q", "-U", user, "-d", database],
        input=readonly_role_sql(ro_user, ro_password, database).encode(),
        check=True,
    )

    log("PostgreSQL : pg_dump (compose) -> pg_restore (cible), schéma retail")
    dump = subprocess.Popen(
        compose("exec", "-T", "db", "pg_dump", "-U", user, "-d", database, "-Fc", "--schema=retail"),
        stdout=subprocess.PIPE,
    )
    restore = subprocess.run(
        [
            *target_exec,
            "pg_restore",
            "-U",
            user,
            "-d",
            database,
            "--clean",
            "--if-exists",
            "--no-owner",
            "--exit-on-error",
        ],
        stdin=dump.stdout,
        check=False,
    )
    assert dump.stdout is not None
    dump.stdout.close()
    if dump.wait() != 0 or restore.returncode != 0:
        sys.exit("Échec pg_dump / pg_restore (voir les messages ci-dessus)")

    # GRANT SELECT ON ALL TABLES ne couvre que les tables existantes : on le rejoue après la restauration
    grants = (
        f"GRANT USAGE ON SCHEMA retail TO {sql_ident(ro_user)};\n"
        f"GRANT SELECT ON ALL TABLES IN SCHEMA retail TO {sql_ident(ro_user)};\n"
    )
    subprocess.run(
        [*target_exec, "psql", "-v", "ON_ERROR_STOP=1", "-q", "-U", user, "-d", database],
        input=grants.encode(),
        check=True,
    )
    out = subprocess.run(
        [*target_exec, "psql", "-At", "-U", user, "-d", database, "-c", "SELECT count(*) FROM retail.fact_sales"],
        capture_output=True,
        text=True,
        check=False,
    )
    log(f"PostgreSQL : OK ({out.stdout.strip() or '?'} lignes dans fact_sales)")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.contextmanager
def port_forward(namespace: str, service: str, remote: int) -> Iterator[str]:
    port = free_port()
    proc = subprocess.Popen(
        ["kubectl", "-n", namespace, "port-forward", f"svc/{service}", f"{port}:{remote}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(50):
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
            if proc.poll() is not None:
                sys.exit(f"kubectl port-forward a échoué : {proc.stderr.read().decode() if proc.stderr else ''}")
            time.sleep(0.2)
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()


def seed_qdrant(source_url: str, target_url: str | None, namespace: str) -> None:
    import httpx

    collection = os.getenv("QDRANT_COLLECTION_NAME", "fashionbi_docs")
    with httpx.Client(timeout=300) as client:
        log(f"Qdrant : instantané de « {collection} » ({source_url})")
        resp = client.post(f"{source_url}/collections/{collection}/snapshots")
        resp.raise_for_status()
        name = resp.json()["result"]["name"]
        snapshot = client.get(f"{source_url}/collections/{collection}/snapshots/{name}")
        snapshot.raise_for_status()
        client.delete(f"{source_url}/collections/{collection}/snapshots/{name}")  # ne pas encombrer le volume
        log(f"Qdrant : {len(snapshot.content) / 1e6:.1f} Mo -> cluster")

        with contextlib.ExitStack() as stack:
            url = target_url or stack.enter_context(port_forward(namespace, "qdrant", 6333))
            up = client.post(
                f"{url}/collections/{collection}/snapshots/upload",
                params={"priority": "snapshot"},
                files={"snapshot": (name, snapshot.content, "application/octet-stream")},
            )
            up.raise_for_status()
            count = client.post(f"{url}/collections/{collection}/points/count", json={"exact": True})
            log(f"Qdrant : OK ({count.json()['result']['count']} points)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Copie PostgreSQL et Qdrant du compose vers le cluster.")
    parser.add_argument("--namespace", default="retailbi")
    parser.add_argument(
        "--target-exec",
        default=None,
        help="préfixe de commande vers le PostgreSQL cible (défaut : kubectl exec -i db-0 --)",
    )
    parser.add_argument("--qdrant-source-url", default=None, help="défaut : http://127.0.0.1:<QDRANT_REST_PORT>")
    parser.add_argument("--qdrant-target-url", default=None, help="défaut : port-forward vers svc/qdrant")
    parser.add_argument("--skip-postgres", action="store_true")
    parser.add_argument("--skip-qdrant", action="store_true")
    args = parser.parse_args(argv)

    load_env()
    target_exec = (
        shlex.split(args.target_exec)
        if args.target_exec
        else ["kubectl", "exec", "-i", "-n", args.namespace, "db-0", "--"]
    )
    if not args.skip_postgres:
        seed_postgres(target_exec)
    if not args.skip_qdrant:
        source = args.qdrant_source_url or f"http://127.0.0.1:{os.getenv('QDRANT_REST_PORT', '6333')}"
        seed_qdrant(source, args.qdrant_target_url, args.namespace)
    log("Terminé. Les pods backend deviennent prêts d'eux-mêmes (sonde /ready) en moins d'une minute.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
