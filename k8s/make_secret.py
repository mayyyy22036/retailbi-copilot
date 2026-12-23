"""Crée le Secret Kubernetes « retailbi-secrets » à partir du .env, sans jamais l'écrire sur le disque.

    python k8s/make_secret.py | kubectl apply -f -
    python k8s/make_secret.py --check      # liste les clés (sans les valeurs) et vérifie les obligatoires

Pourquoi pas « kubectl create secret --from-env-file=.env » : kubectl garde les commentaires de fin de ligne
(« LLM_PROVIDER=groq   # ... » donnerait la valeur « groq   # ... »). python-dotenv lit le .env exactement
comme l'API. La sortie est du JSON (YAML valide), envoyée directement à kubectl : rien n'est commité.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "POSTGRES_READONLY_PASSWORD")
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load_env(path: Path) -> dict[str, str]:
    from dotenv import dotenv_values

    return {k: v for k, v in dotenv_values(path).items() if v is not None and ENV_NAME.match(k)}


def build_secret(values: dict[str, str], name: str = "retailbi-secrets", namespace: str = "retailbi") -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "Opaque",
        "metadata": {"name": name, "namespace": namespace, "labels": {"app.kubernetes.io/part-of": "retailbi-copilot"}},
        "stringData": dict(sorted(values.items())),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--namespace", default="retailbi")
    parser.add_argument("--check", action="store_true", help="affiche les clés seulement")
    args = parser.parse_args(argv)

    if not args.env_file.exists():
        print(f"Fichier introuvable : {args.env_file}", file=sys.stderr)
        return 1
    values = load_env(args.env_file)
    missing = [k for k in REQUIRED if not values.get(k)]
    if missing:
        print(f"Clés obligatoires absentes ou vides dans {args.env_file.name} : {', '.join(missing)}", file=sys.stderr)
        return 1
    if args.check:
        print(f"{len(values)} clés : {', '.join(sorted(values))}")
        return 0
    json.dump(build_secret(values, namespace=args.namespace), sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
