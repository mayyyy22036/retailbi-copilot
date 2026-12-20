"""Branche les analyses avancées dans l'API (à lancer UNE fois, depuis la racine du dépôt ; sans effet si déjà fait).

1. app/main.py : ajoute les routes /api/v1/trends, /forecast, /alerts, /alerts/explain/stream, /analytics/ask/stream.
2. app/routers/chat_v1.py : les questions « en hausse », « prévision », « alerte / rupture » posées dans le chat
   sont traitées par les analyses avancées ; toutes les autres restent au copilote Text-to-SQL / RAG.
   (option --sans-chat pour ne faire que l'étape 1)

  python scripts/patch_analytics.py
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "app" / "main.py"
CHAT = ROOT / "app" / "routers" / "chat_v1.py"

MAIN_BLOCK = """

# --- SHOULD HAVE : hausses (US-17), prévision (US-21), alertes (US-16) et explications (US-22) ---
from app.routers.analytics_v1 import router as analytics_router  # noqa: E402

app.include_router(analytics_router)
"""
# La boucle « async for packet in <flux>: » de la route : <flux> peut être translate(...),
# translate(..., session_id=...) ou observe(...) selon les paquets déjà appliqués, sur une ou plusieurs lignes
# (après ruff format). On le garde tel quel et on le met derrière le hook.
LOOP_START = re.compile(r"^(?P<indent>[ \t]*)async for packet in ", re.M)


def find_loops(text: str) -> list[tuple[int, int, str, str]]:
    """(début, fin, indentation, expression) de chaque boucle ; l'expression peut couvrir plusieurs lignes."""
    found = []
    for m in LOOP_START.finditer(text):
        depth, i = 0, m.end()
        while i < len(text):
            ch = text[i]
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == ":" and depth == 0:
                break
            i += 1
        expr = " ".join(text[m.end() : i].split())
        if expr != "packets":
            found.append((m.start(), i + 1, m.group("indent"), expr))
    return found


CHAT_IMPORT = "from app.routers.analytics_v1 import chat_hook as analytics_chat_hook\n"


def read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:  # garde les fins de ligne Windows (CRLF)
        return f.read()


def write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def eol(text: str, block: str) -> str:
    return block.replace("\n", "\r\n") if "\r\n" in text else block


def patch_main(text: str) -> tuple[str, str]:
    if "analytics_router" in text:
        return text, "[déjà fait] app/main.py contient déjà les routes d'analyse"
    return text.rstrip("\r\n") + eol(text, "\n" + MAIN_BLOCK), "[OK] app/main.py : routes d'analyse ajoutées"


def patch_chat(text: str) -> tuple[str, str]:
    if "analytics_chat_hook" in text:
        return text, "[déjà fait] app/routers/chat_v1.py passe déjà les questions d'analyse avancée"
    if len(find_loops(text)) != 1:
        return text, (
            "[ATTENTION] ligne attendue introuvable dans chat_v1.py (fichier modifié ?). Les routes d'analyse "
            "marchent quand même ; voir GUIDE_ANALYSES_BI.md, étape 3, pour la modification à la main."
        )
    anchor = "from app.services.confidence import"
    if anchor not in text:
        return text, "[ATTENTION] import de confidence introuvable dans chat_v1.py : modification à faire à la main."
    text = text.replace(anchor, eol(text, CHAT_IMPORT) + anchor, 1)
    start, end, ind, expr = find_loops(text)[0]
    expr = expr.replace("( ", "(").replace(" )", ")")
    new = (
        f'{ind}packets = analytics_chat_hook(body.prompt) if body.mode != "doc" else None\n'
        f"{ind}if packets is None:\n{ind}    packets = {expr}\n{ind}async for packet in packets:"
    )
    text = text[:start] + eol(text, new) + text[end:]
    return text, "[OK] app/routers/chat_v1.py : questions d'analyse avancée branchées sur le chat"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sans-chat", action="store_true", help="ne pas modifier chat_v1.py")
    args = parser.parse_args(argv)
    if not MAIN.exists():
        print("[ERREUR] app/main.py introuvable : lancez ce script depuis la racine du dépôt.")
        return 1
    new, msg = patch_main(read(MAIN))
    write(MAIN, new)
    print(msg)
    if args.sans_chat:
        return 0
    if not CHAT.exists():
        print("[ATTENTION] app/routers/chat_v1.py introuvable : seules les routes /api/v1/... sont branchées.")
        return 0
    new, msg = patch_chat(read(CHAT))
    write(CHAT, new)
    print(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
