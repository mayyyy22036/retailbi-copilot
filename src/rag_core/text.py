"""Normalisation du texte et comptage approximatif de tokens."""

from __future__ import annotations

import re
import unicodedata

_TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_CHAR_REPLACEMENTS = {
    " ": " ",   # espace insécable
    " ": " ",   # espace fine insécable
    " ": " ",   # espace fine
    "​": "",    # espace de largeur nulle
    "﻿": "",    # BOM
}


def count_tokens(text: str) -> int:
    """Compte approximatif : un token par mot ou par signe de ponctuation.

    C'est une approximation volontairement simple et sans dépendance. Un tokenizer BPE
    comme celui de bge-m3 produit en général plus de tokens que ce comptage pour du
    français : les tailles annoncées sont donc des bornes basses, très en dessous de la
    limite du modèle (8 192 tokens).
    """
    return len(_TOKEN_RE.findall(text))


def normalize_text(text: str) -> str:
    """Normalise le texte sans abîmer les blocs de code ni les tableaux markdown.

    - Unicode NFC, espaces insécables remplacés, BOM et caractères de largeur nulle retirés.
    - Fins de ligne unifiées en `\\n`.
    - Espaces multiples réduits, sauf dans les blocs de code et les lignes de tableau.
    - Plus de deux sauts de ligne consécutifs réduits à deux.
    """
    text = unicodedata.normalize("NFC", text)
    for source, replacement in _CHAR_REPLACEMENTS.items():
        text = text.replace(source, replacement)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    lines: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            lines.append(line.rstrip())
        elif in_fence or stripped.startswith("|"):
            lines.append(line.rstrip())
        else:
            lines.append(re.sub(r"(?<=\S)[ \t]{2,}", " ", line).rstrip())

    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"
