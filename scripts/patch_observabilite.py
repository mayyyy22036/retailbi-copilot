"""Branche le cache sémantique, le tracing et les routes KPI dans l'API (à lancer UNE fois, racine du dépôt).

Deux modifications, sans rien supprimer, sans effet si elles sont déjà faites (copie .avant_observabilite) :
  1. app/routers/chat_v1.py : le flux du chat passe par observe() (cache + trace), même format de paquets ;
  2. app/main.py           : ajoute le routeur app/routers/insights.py (/api/v1/kpi, /metrics, /cache).

    python scripts/patch_observabilite.py
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT / "app" / "routers" / "chat_v1.py"
MAIN = ROOT / "app" / "main.py"

CALL_RE = re.compile(
    r"translate\(\s*run\.stream\(\s*body\.prompt\s*,\s*body\.mode\s*(?:,\s*session_id\s*=\s*body\.session_id\s*)?\)"
    r"\s*,\s*body\.top_k\s*,\s*tracked\s*\)"
)
CALL_NEW = "observe(run, tracked, body)"
IMPORT_LINE = "from app.services.pipeline import observe\n"
IMPORT_ANCHORS = ("from app.services.confidence import", "from sse_starlette.sse import EventSourceResponse")
MAIN_BLOCK = """

# --- Tracing (US-09), cache sémantique (US-10), KPI (US-19) : /api/v1/kpi, /api/v1/metrics, /api/v1/cache ---
from app.routers.insights import router as insights_router  # noqa: E402

app.include_router(insights_router)
"""


def read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:  # garde les fins de ligne Windows (CRLF)
        return f.read()


def write(path: Path, text: str) -> None:
    backup = path.with_suffix(path.suffix + ".avant_observabilite")
    if not backup.exists():
        shutil.copyfile(path, backup)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def eol(text: str, block: str) -> str:
    return block.replace("\n", "\r\n") if "\r\n" in text else block


def patch_chat(text: str) -> tuple[str, str]:
    if CALL_NEW in text:
        return text, "[déjà fait] app/routers/chat_v1.py passe déjà par observe()"
    matches = CALL_RE.findall(text)
    if len(matches) != 1:
        return text, (
            "[ÉCHEC] app/routers/chat_v1.py : appel translate(run.stream(...), body.top_k, tracked) "
            f"trouvé {len(matches)} fois (1 attendu). Rien n'a été modifié : envoie-moi le fichier."
        )
    text = CALL_RE.sub(CALL_NEW, text)
    if IMPORT_LINE.strip() not in text:
        lines = text.splitlines(keepends=True)
        for anchor in IMPORT_ANCHORS:
            idx = next((i for i, line in enumerate(lines) if line.startswith(anchor)), None)
            if idx is not None:
                lines.insert(idx + 1, eol(text, IMPORT_LINE))
                break
        else:
            return text, "[ÉCHEC] app/routers/chat_v1.py : ligne d'import de référence introuvable."
        text = "".join(lines)
    return text, "[OK] app/routers/chat_v1.py : le chat passe par observe() (cache + trace)"


def patch_main(text: str) -> tuple[str, str]:
    if "insights_router" in text:
        return text, "[déjà fait] app/main.py contient déjà le routeur insights"
    return text.rstrip("\r\n") + eol(text, "\n" + MAIN_BLOCK), "[OK] app/main.py : routes /api/v1/kpi, /metrics, /cache"


def ensure_gitignore() -> str:
    """Les traces contiennent les questions posées, .env.langfuse des secrets : jamais dans Git."""
    path = ROOT / ".gitignore"
    text = read(path) if path.exists() else ""
    present = {line.strip() for line in text.splitlines()}
    missing = [entry for entry in ("logs/", ".env.langfuse") if entry not in present]
    if not missing:
        return "[déjà fait] .gitignore ignore logs/ et .env.langfuse"
    block = ("" if not text or text.endswith(("\n", "\r\n")) else "\n") + "\n".join(missing) + "\n"
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text + eol(text, block))
    return f"[OK] .gitignore : {', '.join(missing)} ajouté(s)"


def main() -> int:
    for path in (CHAT, MAIN, ROOT / "app" / "services" / "pipeline.py", ROOT / "app" / "routers" / "insights.py"):
        if not path.exists():
            print(f"[ERREUR] fichier introuvable : {path.relative_to(ROOT)} (dézippe le paquet à la racine du dépôt)")
            return 1
    chat_before, main_before = read(CHAT), read(MAIN)
    chat_after, chat_msg = patch_chat(chat_before)
    if chat_msg.startswith("[ÉCHEC]"):
        print(chat_msg)
        return 1
    main_after, main_msg = patch_main(main_before)
    if chat_after != chat_before:
        write(CHAT, chat_after)
    if main_after != main_before:
        write(MAIN, main_after)
    print(chat_msg)
    print(main_msg)
    print(ensure_gitignore())
    return 0


if __name__ == "__main__":
    sys.exit(main())
