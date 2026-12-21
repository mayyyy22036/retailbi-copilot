"""Crée .env.langfuse (secrets aléatoires de Langfuse auto-hébergé) et affiche les 4 lignes à ajouter au .env.

    python scripts/gen_langfuse_env.py            # ne remplace jamais un .env.langfuse existant
    python scripts/gen_langfuse_env.py --force    # régénère (efface les comptes Langfuse : voir le guide)

.env.langfuse contient des secrets : il est ajouté au .gitignore par ce script, ne le commitez jamais.
"""

from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env.langfuse"
GITIGNORE = ROOT / ".gitignore"


def build(password_admin: str | None = None) -> dict[str, str]:
    return {
        "LF_POSTGRES_PASSWORD": secrets.token_hex(16),
        "LF_CLICKHOUSE_PASSWORD": secrets.token_hex(16),
        "LF_MINIO_PASSWORD": secrets.token_hex(16),
        "LF_REDIS_PASSWORD": secrets.token_hex(16),
        "LF_SALT": secrets.token_hex(16),
        "LF_ENCRYPTION_KEY": secrets.token_hex(32),  # 64 caractères hexadécimaux, exigé par Langfuse
        "LF_NEXTAUTH_SECRET": secrets.token_hex(32),
        "LANGFUSE_PROJECT_ID": "retailbi-copilot",
        "LANGFUSE_PUBLIC_KEY": "pk-lf-" + secrets.token_hex(16),
        "LANGFUSE_SECRET_KEY": "sk-lf-" + secrets.token_hex(16),
        "LANGFUSE_INIT_USER_EMAIL": "admin@retailbi.local",
        "LANGFUSE_INIT_USER_PASSWORD": password_admin or secrets.token_urlsafe(12),
        "LANGFUSE_WEB_PORT": "3001",
    }


def ensure_gitignored() -> None:
    lines = GITIGNORE.read_text(encoding="utf-8").splitlines() if GITIGNORE.exists() else []
    if ".env.langfuse" not in (line.strip() for line in lines):
        with open(GITIGNORE, "a", encoding="utf-8") as f:
            f.write(("\n" if lines and lines[-1] else "") + ".env.langfuse\n")
        print("[OK] .env.langfuse ajouté au .gitignore")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="remplace un .env.langfuse existant")
    args = parser.parse_args()
    ensure_gitignored()
    if ENV_FILE.exists() and not args.force:
        values = dict(line.split("=", 1) for line in ENV_FILE.read_text(encoding="utf-8").splitlines() if "=" in line)
        print("[déjà fait] .env.langfuse existe (rien n'est remplacé)")
    else:
        values = build()
        ENV_FILE.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
        print("[OK] .env.langfuse créé (secrets aléatoires)")
    port = values.get("LANGFUSE_WEB_PORT", "3001")
    print("\nAjoutez ces lignes à votre .env (celui de l'API) :\n")
    print(f"LANGFUSE_HOST=http://127.0.0.1:{port}")
    print(f"LANGFUSE_PUBLIC_KEY={values['LANGFUSE_PUBLIC_KEY']}")
    print(f"LANGFUSE_SECRET_KEY={values['LANGFUSE_SECRET_KEY']}")
    print(f"LANGFUSE_PROJECT_ID={values['LANGFUSE_PROJECT_ID']}")
    print(
        f"\nInterface : http://localhost:{port}  (e-mail {values['LANGFUSE_INIT_USER_EMAIL']}, mot de passe "
        "LANGFUSE_INIT_USER_PASSWORD dans .env.langfuse)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
