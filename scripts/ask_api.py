"""Pose une question à l'API en cours d'exécution et affiche le flux SSE, événement par événement.

    python scripts/ask_api.py "Quelles sont les 5 couleurs les plus vendues ?"
    python scripts/ask_api.py "Comment calcule-t-on le panier moyen ?" --mode doc
"""

from __future__ import annotations

import argparse
import json
import sys

import httpx


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--mode", default="auto", choices=["auto", "sql", "doc"])
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    event = None
    ok = False
    with httpx.Client(timeout=httpx.Timeout(300.0, connect=5.0)) as client, \
            client.stream("POST", f"{args.url}/chat/stream",
                          json={"question": args.question, "mode": args.mode}) as resp:
        if resp.status_code != 200:
            print(f"HTTP {resp.status_code} : {resp.read().decode('utf-8', 'replace')}")
            return 1
        for line in resp.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
                continue
            if not line.startswith("data:") or event is None:
                continue
            data = json.loads(line[5:].strip())
            if event == "retrieval":
                print("\n[retrieval] chunks :", ", ".join(c.get("chunk_id", "?") for c in data["chunks"]))
            elif event == "sql_rejected":
                print(f"\n[sql refusé, essai {data['attempt']}] {data['reason']}")
            elif event == "sql":
                print(f"\n[sql] {data['sql']}")
            elif event == "rows":
                synth = "  (STOCK SYNTHÉTIQUE)" if data["synthetic"] else ""
                print(f"\n[rows] {data['row_count']} ligne(s){synth}  colonnes : {data['columns']}")
                for row in data["rows"][:10]:
                    print("   ", row)
                print("\n[réponse] ", end="")
            elif event == "token":
                print(data["text"], end="", flush=True)
            elif event == "done":
                ok = True
                print(f"\n\n[done] type : {data['kind']}")
                print("[latences ms]", json.dumps(data["timings"], ensure_ascii=False))
            elif event == "error":
                print(f"\n[ERREUR, étape {data['stage']}] {data['message']}")
            event = None
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
