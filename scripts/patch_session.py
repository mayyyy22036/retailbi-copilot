"""Transmet le session_id de la conversation au copilote (questions de suivi : « analyse ces résultats »).

Modifie 3 lignes, sans rien enlever (à lancer UNE fois depuis la racine du dépôt, sans effet si c'est déjà fait) :
  - app/schemas.py           : ChatRequest accepte un session_id facultatif (route S4 /chat/stream) ;
  - app/main.py              : /chat/stream passe ce session_id au service ;
  - app/routers/chat_v1.py   : /api/v1/chat/stream passe le session_id envoyé par le frontend.

    python scripts/patch_session.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EDITS = [
    (
        "app/schemas.py",
        "session_id: str | None",
        """    mode: Literal["auto", "sql", "doc"] = Field(""",
        """    session_id: str | None = Field(default=None, max_length=100, description="conversation (questions de suivi)")
    mode: Literal["auto", "sql", "doc"] = Field(""",
    ),
    (
        "app/main.py",
        "session_id=body.session_id",
        "service.stream(body.question, body.mode)",
        "service.stream(body.question, body.mode, session_id=body.session_id)",
    ),
    (
        "app/routers/chat_v1.py",
        "session_id=body.session_id",
        "run.stream(body.prompt, body.mode)",
        "run.stream(body.prompt, body.mode, session_id=body.session_id)",
    ),
]


def main() -> int:
    plans = []
    for rel, marker, old, new in EDITS:
        path = ROOT / rel
        raw = path.read_bytes().decode("utf-8")
        crlf = "\r\n" in raw
        text = raw.replace("\r\n", "\n")
        if marker in text:
            print(f"[déjà fait] {rel}")
            continue
        if text.count(old) != 1:
            print(f"[ÉCHEC] {rel} : ligne attendue introuvable ({old!r}). Rien n'a été modifié.")
            return 1
        plans.append((path, rel, text.replace(old, new), crlf))
    for path, rel, text, crlf in plans:
        shutil.copyfile(path, path.with_suffix(path.suffix + ".avant_session"))
        path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
        print(f"[OK] {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
