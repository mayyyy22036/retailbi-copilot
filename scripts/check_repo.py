"""Contrôle d'hygiène du dépôt (séance 6), lancé en local et dans la CI.

1. Aucun secret commité (règle du cours : -3 points) : .env suivi par Git, clés d'API reconnaissables,
   mots de passe réels dans les fichiers d'exemple.
2. Les fichiers de données dont les tests ont besoin sont bien dans Git (sinon la CI échoue).

    python scripts/check_repo.py

Ne lit que les fichiers suivis par Git (git ls-files) : le .env local n'est jamais ouvert.
Code de sortie 1 s'il y a un problème.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Fichiers lus par les tests : ils doivent être versionnés pour que la CI les trouve.
REQUIRED_FOR_TESTS = [
    "data/raw/corpus/glossaire_kpi.md",
    "data/raw/corpus/dictionnaire_donnees.md",
    "data/raw/corpus/regles_metier.md",
    "data/eval/benchmark_questions.jsonl",
    "data/benchmark_golden.json",
    "data/text2sql_golden.json",
]

# Formats de clés reconnaissables (Groq, OpenAI, Hugging Face, GitHub, AWS, clés privées).
TOKEN_PATTERNS = {
    "clé Groq": re.compile(r"\bgsk_[A-Za-z0-9]{20,}"),
    "clé OpenAI / compatible": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    "jeton Hugging Face": re.compile(r"\bhf_[A-Za-z0-9]{30,}"),
    "jeton GitHub": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    "clé AWS": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "clé privée": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
# Dans les fichiers de configuration : VARIABLE_SECRETE=valeur (hors valeurs factices).
ASSIGNMENT = re.compile(r"^\s*([A-Z0-9_]*(?:KEY|PASSWORD|SECRET|TOKEN)[A-Z0-9_]*)\s*[=:]\s*['\"]?([^'\"\s#]*)")
PLACEHOLDERS = ("change", "example", "exemple", "xxx", "votre", "your", "<", "${", "dummy", "test", "factice", "...")
CONFIG_SUFFIXES = (".env", ".ajout", ".example", ".ini", ".cfg", ".toml", ".yml", ".yaml", ".txt")
TEXT_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".md", ".sql", ".sh", ".ps1", *CONFIG_SUFFIXES)
SKIP = ("package-lock.json",)


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return [line for line in out.stdout.splitlines() if line]


def is_env_file(name: str) -> bool:
    base = Path(name).name
    return base == ".env" or (base.startswith(".env") and not base.endswith((".example", ".ajout")))

def is_number(value: str) -> bool:
    """Un nombre (ex. TOKEN_CHARS_PER_TOKEN=4) est un réglage, pas un secret."""
    return value.replace(".", "", 1).isdigit()



def scan(path: str) -> list[str]:
    problems: list[str] = []
    base = Path(path).name
    if base in SKIP or not (base.endswith(TEXT_SUFFIXES) or base.startswith(".env")):
        return problems
    try:
        text = (ROOT / path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return problems
    for number, line in enumerate(text.splitlines(), start=1):
        for label, pattern in TOKEN_PATTERNS.items():
            if pattern.search(line):
                problems.append(f"{path}:{number} : {label} probable")
        if base.startswith(".env") or base.endswith(CONFIG_SUFFIXES):
            match = ASSIGNMENT.match(line)
            value = match.group(2) if match else ""
            if value and not value.lower().startswith(PLACEHOLDERS) and not is_number(value):
                problems.append(f"{path}:{number} : {match.group(1)} a une valeur qui ressemble à un vrai secret")
    return problems


def main() -> int:
    try:
        files = tracked_files()
    except (OSError, subprocess.CalledProcessError):
        print("[ERREUR] git introuvable ou dossier hors dépôt Git : lancez ce script à la racine du dépôt.")
        return 1

    problems = [
        f"{name} : fichier d'environnement suivi par Git (git rm --cached {name})"
        for name in files
        if is_env_file(name)
    ]
    for name in files:
        problems.extend(scan(name))
    missing = [name for name in REQUIRED_FOR_TESTS if name not in files]

    if problems:
        print("[ERREUR] Secrets possibles dans le dépôt :")
        for problem in problems:
            print(f"  - {problem}")
    else:
        print(f"[OK] Aucun secret détecté dans {len(files)} fichiers suivis par Git.")
    if missing:
        print("[ERREUR] Fichiers lus par les tests mais absents de Git (la CI échouera) :")
        for name in missing:
            print(f"  - {name}   ->  git add -f {name}")
    else:
        print("[OK] Les données de test (corpus, goldens) sont versionnées.")
    return 1 if problems or missing else 0


if __name__ == "__main__":
    sys.exit(main())
