"""Petits ajouts dans des fichiers partagés, sans les remplacer (d'autres paquets les modifient aussi).

    python scripts/patch_toute_analyse.py

- app/routers/chat_v1.py : transmet au frontend les libellés métier des colonnes (``labels``) et l'alerte
  « résultat tronqué » (``truncated``) ; garde le moteur d'analyse quand la route chronomètre le LLM.
- tests/fakes_s4.py : ajoute ``LLMCopilot`` (service dont le SQL est toujours écrit par le LLM).
- tests/conftest.py, tests/test_api.py, tests/test_chat_v1.py : ces tests vérifient le chemin LLM
  (corrections, refus, chronométrage) : ils utilisent ``LLMCopilot`` au lieu de ``CopilotService``.

Rejouable : une modification déjà faite est signalée « [déjà fait] ». Si un motif n'est pas trouvé, le fichier
n'est pas modifié et la ligne « [ÉCHEC] » dit lequel : envoie-la à Claude.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAILED: list[str] = []


def read(path: Path) -> tuple[str, str]:
    raw = path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), newline


def write(path: Path, text: str, newline: str) -> None:
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))


def patch_chat_v1() -> None:
    path = ROOT / "app" / "routers" / "chat_v1.py"
    if not path.exists():
        FAILED.append(f"{path} introuvable")
        print(f"[ÉCHEC] {path} introuvable")
        return
    text, nl = read(path)
    original = text
    steps = []

    # 1. with_tracking : le service chronométré garde le calendrier et le moteur d'analyse
    if re.search(r"planner=(service\.planner|getattr\(service)", text):
        steps.append("[déjà fait] chat_v1.py : with_tracking garde le moteur d'analyse")
    else:
        pattern = re.compile(
            r"CopilotService\(\s*service\.retrieve,\s*tracked,\s*service\.executor,\s*max_rows=service\.max_rows\s*\)"
        )
        if pattern.search(text):
            text = pattern.sub(
                "CopilotService(service.retrieve, tracked, service.executor, max_rows=service.max_rows,\n"
                '                          calendar=getattr(service, "calendar", None),\n'
                '                          planner=getattr(service, "planner", True))',
                text,
                count=1,
            )
            steps.append("[OK] chat_v1.py : with_tracking garde le moteur d'analyse")
        else:
            FAILED.append("chat_v1.py : appel CopilotService(...) de with_tracking non trouvé")

    # 2. paquet rows : libellés et troncature
    if '"labels": dict(event.get("labels")' in text:
        steps.append("[déjà fait] chat_v1.py : rows transmet labels et truncated")
    else:
        pattern = re.compile(r'("type": "rows",.*?"synthetic": synthetic)\}', re.DOTALL)
        if pattern.search(text):
            text = pattern.sub(
                r'\1, "labels": dict(event.get("labels") or {}),' + "\n"
                r'                   "truncated": bool(event.get("truncated"))}',
                text,
                count=1,
            )
            steps.append("[OK] chat_v1.py : rows transmet labels et truncated")
        else:
            FAILED.append('chat_v1.py : paquet {"type": "rows", ...} non trouvé')

    # 3. source SQL (Source Drawer) : libellés aussi
    if "labels: dict[str, str] | None = None) -> dict[str, Any]:" in text:
        steps.append("[déjà fait] chat_v1.py : sql_citation transmet labels")
    else:
        sig = re.compile(r"(def sql_citation\([^)]*?synthetic: bool)\)(\s*->\s*dict\[str, Any\]:)")
        meta = re.compile(r'("row_count": len\(rows\), "synthetic": synthetic)\}')
        call = re.compile(r"sql_citation\((sql_info\[\"sql\"\], sql_info\[\"tables\"\], columns, rows, synthetic)\)")
        if sig.search(text) and meta.search(text) and call.search(text):
            text = sig.sub(r"\1, labels: dict[str, str] | None = None)\2", text, count=1)
            text = meta.sub(r'\1, "labels": labels or {}}', text, count=1)
            text = call.sub(
                r'sql_citation(\1,\n                                          dict(event.get("labels") or {}))',
                text,
                count=1,
            )
            steps.append("[OK] chat_v1.py : sql_citation transmet labels")
        else:
            FAILED.append("chat_v1.py : sql_citation (signature, métadonnées ou appel) non trouvé")

    if any(f.startswith("chat_v1.py") for f in FAILED):
        print("[ÉCHEC] chat_v1.py non modifié : " + " ; ".join(f for f in FAILED if f.startswith("chat_v1.py")))
        return
    if text != original:
        write(path, text, nl)
    for step in steps:
        print(step)


FAKE = '''

def LLMCopilot(*args, **kwargs):
    """CopilotService dont le SQL est TOUJOURS écrit par le LLM (tests du chemin LLM : corrections, refus...)."""
    from app.services.text_to_sql import CopilotService

    kwargs.setdefault("planner", False)
    return CopilotService(*args, **kwargs)
'''


def patch_tests() -> None:
    fakes = ROOT / "tests" / "fakes_s4.py"
    if not fakes.exists():
        FAILED.append("tests/fakes_s4.py introuvable")
        print("[ÉCHEC] tests/fakes_s4.py introuvable")
        return
    text, nl = read(fakes)
    if "def LLMCopilot" in text:
        print("[déjà fait] tests/fakes_s4.py : LLMCopilot")
    else:
        write(fakes, text.rstrip("\n") + "\n" + FAKE, nl)
        print("[OK] tests/fakes_s4.py : LLMCopilot ajouté")

    touched: list[str] = []
    for name in ("conftest.py", "test_api.py", "test_chat_v1.py"):
        path = ROOT / "tests" / name
        if not path.exists():
            print(f"[absent] tests/{name} (rien à faire)")
            continue
        text, nl = read(path)
        calls = len(re.findall(r"(?<![\w.])CopilotService\(", text))
        if not calls:
            print(f"[déjà fait] tests/{name}")
            continue
        text = re.sub(r"(?<![\w.])CopilotService\(", "LLMCopilot(", text)
        if "LLMCopilot" not in text.split("LLMCopilot(")[0]:
            if re.search(r"^from fakes_s4 import ", text, re.MULTILINE):
                text = re.sub(r"^from fakes_s4 import ", "from fakes_s4 import LLMCopilot, ", text, count=1, flags=re.M)
            else:
                anchor = re.search(r"^(import |from (?!__future__))", text, re.MULTILINE)
                pos = anchor.start() if anchor else 0
                text = text[:pos] + "from fakes_s4 import LLMCopilot  # noqa: E402\n" + text[pos:]
        write(path, text, nl)
        touched.append(str(path))
        print(f"[OK] tests/{name} : {calls} service(s) en mode LLM (LLMCopilot)")
    if touched:
        # imports remis en ordre, import CopilotService devenu inutile retiré (règles I001 et F401 de la CI)
        done = subprocess.run(
            [sys.executable, "-m", "ruff", "check", "--fix", "--select", "I001,F401", "--quiet", *touched],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode == 0:
            print("[OK] imports des tests remis en ordre (ruff --fix)")
        else:
            print("[à faire] lance : ruff check --fix tests/conftest.py tests/test_api.py tests/test_chat_v1.py")


def main() -> int:
    patch_chat_v1()
    patch_tests()
    if FAILED:
        print("\nÀ envoyer à Claude :\n- " + "\n- ".join(FAILED))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
