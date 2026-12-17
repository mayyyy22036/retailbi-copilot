"""Branche la route de la séance 5 dans l'API de la séance 4 (à lancer UNE fois, depuis la racine du dépôt).

Deux petites modifications, sans rien supprimer, et sans effet si elles sont déjà faites :
  1. app/main.py : ajoute la route POST /api/v1/chat/stream (fichier app/routers/chat_v1.py).
  2. app/services/text_to_sql.py : ajoute parent_id à chaque chunk de l'événement retrieval,
     pour relier exactement la citation [n] du LLM à l'extrait n et à son chunk.

    python scripts/patch_s5_backend.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "app" / "main.py"
T2S = ROOT / "app" / "services" / "text_to_sql.py"
ROUTER = ROOT / "app" / "routers" / "chat_v1.py"

MAIN_BLOCK = '''

# --- Séance 5 : route du frontend au format du prof (status / sources / token / done) ---
from app.routers.chat_v1 import router as chat_v1_router  # noqa: E402

app.include_router(chat_v1_router)
'''
T2S_OLD = '"chunks": [{"chunk_id": c.chunk_id, "doc_id": c.doc_id, "section": c.section,'
T2S_NEW = ('"chunks": [{"chunk_id": c.chunk_id, "doc_id": c.doc_id, "section": c.section,\n'
           '                        "parent_id": getattr(c, "parent_id", None),')


def read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:  # garde les fins de ligne Windows (CRLF)
        return f.read()


def write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def eol(text: str, block: str) -> str:
    return block.replace("\n", "\r\n") if "\r\n" in text else block


def main() -> int:
    ok = True
    for path in (MAIN, T2S, ROUTER):
        if not path.exists():
            print(f"[ERREUR] fichier introuvable : {path.relative_to(ROOT)}")
            ok = False
    if not ok:
        print("Lancez ce script depuis la racine du dépôt, après avoir dézippé seance5.zip.")
        return 1

    text = read(MAIN)
    if "chat_v1_router" in text:
        print("[déjà fait] app/main.py contient déjà la route /api/v1/chat/stream")
    else:
        write(MAIN, text.rstrip("\r\n") + eol(text, "\n" + MAIN_BLOCK))
        print("[OK] app/main.py : route /api/v1/chat/stream ajoutée")

    text = read(T2S)
    if '"parent_id": ' in text:
        print("[déjà fait] app/services/text_to_sql.py envoie déjà parent_id")
    elif text.count(T2S_OLD) == 1:
        write(T2S, text.replace(T2S_OLD, eol(text, T2S_NEW)))
        print("[OK] app/services/text_to_sql.py : parent_id ajouté aux chunks")
    else:
        print("[ATTENTION] ligne attendue introuvable dans text_to_sql.py (fichier modifié ?).")
        print("            Les citations marcheront quand même (correspondance par section), en moins exact.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
