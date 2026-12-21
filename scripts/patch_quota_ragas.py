"""Remet dans app/services/rag_engine.py la gestion du quota LLM de la séance 3 (version v4) si elle manque.

Corrige l'échec : ImportError: cannot import name 'QuotaExceededError' from 'app.services.rag_engine'
(tests/test_rag_engine.py et scripts/evaluate_ragas.py de la version finale de la S3).

Ajoute seulement, sans rien enlever (le patch du reranker int8 de la S5 et le prompt actuel sont gardés) :
  - la classe QuotaExceededError ;
  - dans OpenAICompatibleLLM.stream : waited_s (attente due aux 429) et l'arrêt propre si l'attente > 120 s ;
  - dans les latences : llm_wait_ms, et TTFT sans l'attente de quota.

À lancer UNE fois depuis la racine du dépôt (sans effet si c'est déjà fait) :
    python scripts/patch_quota_ragas.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "app" / "services" / "rag_engine.py"

CLASS = '''class QuotaExceededError(RuntimeError):
    """Limite de débit longue (quota par jour ou par heure) : inutile d'attendre dans le script."""


class OpenAICompatibleLLM:'''

STEPS = [
    ("classe QuotaExceededError", "class QuotaExceededError", "class OpenAICompatibleLLM:", CLASS),
    (
        "waited_s",
        "self.waited_s = 0.0",
        """        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0)) as client:""",
        """        self.waited_s = 0.0   # attente due aux 429, exclue des latences mesurées
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0)) as client:""",
    ),
    (
        "arrêt si attente > 120 s",
        "raise QuotaExceededError(",
        """                        wait = float(resp.headers.get("retry-after") or 2 ** (attempt + 1))
""",
        """                        wait = float(resp.headers.get("retry-after") or 2 ** (attempt + 1))
                        if wait > 120:
                            raise QuotaExceededError(
                                f"Quota du fournisseur LLM atteint (réessai possible dans {wait / 60:.0f} min). "
                                "Attends, ou change de modèle (LLM_MODEL) : chaque modèle Groq a son propre quota."
                            )
""",
    ),
    (
        "cumul de l'attente",
        "self.waited_s += wait",
        """                        await asyncio.sleep(wait)
                        continue""",
        """                        await asyncio.sleep(wait)
                        self.waited_s += wait
                        continue""",
    ),
    (
        "latences sans l'attente de quota",
        'timings["llm_wait_ms"]',
        """                timings["ttft_ms"] = (time.perf_counter() - llm_start) * 1000
                timings["first_token_e2e_ms"] = (time.perf_counter() - started) * 1000""",
        """                waited_ms = getattr(self.llm, "waited_s", 0.0) * 1000   # attentes de quota exclues
                timings["llm_wait_ms"] = waited_ms
                timings["ttft_ms"] = (time.perf_counter() - llm_start) * 1000 - waited_ms
                timings["first_token_e2e_ms"] = (time.perf_counter() - started) * 1000 - waited_ms""",
    ),
]


def main() -> int:
    raw = TARGET.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    text = raw.replace("\r\n", "\n")
    changed = False
    for name, done_marker, old, new in STEPS:
        if done_marker in text:
            print(f"[déjà fait] {name}")
            continue
        if text.count(old) != 1:
            print(f"[ÉCHEC] {name} : passage attendu introuvable dans {TARGET.name}. Rien n'a été modifié.")
            print(
                "Envoie à Claude la sortie de : Select-String -Path app/services/rag_engine.py -Pattern '429|ttft_ms' -Context 3"
            )
            return 1
        text = text.replace(old, new)
        changed = True
        print(f"[OK] {name}")
    if changed:
        shutil.copyfile(TARGET, TARGET.with_suffix(".py.avant_quota"))
        TARGET.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
        print(f"Copie de l'ancien fichier : {TARGET.with_suffix('.py.avant_quota').name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
