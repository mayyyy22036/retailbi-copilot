"""Mémoire de conversation (par session_id) pour les questions de suivi, sans LLM.

  « Compare les ventes d'août et de septembre 2020 » puis « Analyse ces résultats »
      -> le copilote reprend la requête et le résultat précédents et lance une requête d'APPROFONDISSEMENT
         (décomposition par segment, contributions à l'écart) au lieu de chercher dans la documentation.
  « Et pour Menswear ? », « et le mois dernier ? »
      -> la question précédente est reprise avec seulement ce changement.

Stockage en mémoire du processus (perdu au redémarrage de l'API) : suffisant pour la démo. Le guide du prof
prévoit un historique en base (models.py) : ce module en est la version simple, remplaçable plus tard.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from app.services.periods import Period

MAX_SESSIONS = 200
MAX_AGE_S = 4 * 3600
MAX_ROWS_KEPT = 50

_ANALYSIS_RE = re.compile(
    r"\banalys|\binterpret|\bcommente|\bdevelopp|\bexplique|\bpourquoi\b|qu.en (penses|pensez|conclu)|"
    r"\bconclu(re|sion)|\bretenir\b|\bapprofondi|\bdetaille|\bcreuse|\bdecompos|\bd'ou vien|\bqui explique|"
    r"\binsight|\bque (dire|disent)"
)
_REFERENCE_RE = re.compile(
    r"\b(ces|ce|cet|cette|les|le|la|du|des|au) (resultats?|chiffres?|donnees|baisse|hausse|recul|tendance|courbe|"
    r"graphiques?|tableau|evolutions?|variations?|comparaisons?|ecarts?|ventes|reponse|classement)\b|"
    r"\b(ca|cela|ceci)\b|\bci-dessus\b|\bprecedent"
)
_DEFINITION_RE = re.compile(r"definition|\bdefini|\bformule|\bsignifie|veut dire|\bc'est quoi|\bmethode")
_ELLIPTIC_RE = re.compile(
    r"^\s*(et|meme chose|pareil|idem|maintenant|plutot|refais|meme question|et si|seulement|uniquement)\b"
)


def _ascii(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("’", "'")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower()).strip()


def is_analysis_request(question: str) -> bool:
    """« Analyse ces résultats », « pourquoi cette baisse ? », « qu'en conclure ? »..."""
    q = _ascii(question)
    if not _ANALYSIS_RE.search(q) or _DEFINITION_RE.search(q):
        return False
    return bool(_REFERENCE_RE.search(q)) or len(q.split()) <= 6


def refers_to_previous(question: str) -> bool:
    """Demande d'analyse qui renvoie explicitement à un résultat affiché (« ces résultats », « cette baisse »)."""
    return is_analysis_request(question) and bool(_REFERENCE_RE.search(_ascii(question)))


def is_elliptic_followup(question: str) -> bool:
    """« Et pour Menswear ? », « et le mois dernier ? », « même chose en unités »."""
    q = _ascii(question)
    return bool(_ELLIPTIC_RE.search(q)) and len(q.split()) <= 14


@dataclass
class Turn:
    question: str
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    answer: str = ""
    period: Period | None = None
    comparison: tuple[Period, Period] | None = None
    facts: list[str] = field(default_factory=list)
    at: float = field(default_factory=time.time)
    plan: Any = None  # AnalysisPlan de la question (relances : même mesure, même axe, même période)


class ConversationStore:
    """Dernier échange chiffré de chaque session (LRU, durée de vie limitée)."""

    def __init__(self, max_sessions: int = MAX_SESSIONS, max_age_s: float = MAX_AGE_S) -> None:
        self.max_sessions, self.max_age_s = max_sessions, max_age_s
        self._turns: OrderedDict[str, Turn] = OrderedDict()

    def get(self, session_id: str | None) -> Turn | None:
        if not session_id:
            return None
        turn = self._turns.get(session_id)
        if turn is None or time.time() - turn.at > self.max_age_s:
            self._turns.pop(session_id, None)
            return None
        return turn

    def put(self, session_id: str | None, turn: Turn) -> None:
        if not session_id:
            return
        turn.rows = turn.rows[:MAX_ROWS_KEPT]
        self._turns[session_id] = turn
        self._turns.move_to_end(session_id)
        while len(self._turns) > self.max_sessions:
            self._turns.popitem(last=False)

    def clear(self) -> None:
        self._turns.clear()


STORE = ConversationStore()
