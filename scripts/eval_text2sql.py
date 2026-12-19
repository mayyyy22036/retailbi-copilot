"""Évalue l'exactitude d'exécution du Text-to-SQL sur data/text2sql_golden.json (API lancée au préalable).

Pour chaque question : le copilote génère et exécute son SQL (POST /chat/stream, mode auto), la requête de
référence est exécutée par POST /sql, puis on compare les deux résultats.
Comparaison : mêmes lignes, sans tenir compte de l'ordre des lignes ni des colonnes, nombres arrondis à
3 chiffres significatifs. Une question « sans SQL attendu » est juste si aucune requête n'est produite.

    python scripts/eval_text2sql.py --pause 5
    python scripts/eval_text2sql.py --only t01 t03

Écrit docs/eval_text2sql.json. Les chiffres viennent de VOTRE machine : ne jamais les inventer.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def normalize_value(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return float(f"{float(value):.3g}")
    return str(value).strip()


def normalize_rows(rows: list[list]) -> list[tuple]:
    return sorted(tuple(sorted(repr(normalize_value(v)) for v in row)) for row in rows)


def same_result(rows_a: list[list], rows_b: list[list]) -> bool:
    return normalize_rows(rows_a) == normalize_rows(rows_b)


def ask(client: httpx.Client, url: str, question: str) -> dict:
    out = {"sql": None, "rows": None, "error": None, "rejections": 0, "kind": None, "timings": {}}
    event = None
    t0 = time.perf_counter()
    with client.stream("POST", f"{url}/chat/stream", json={"question": question, "mode": "auto"}) as resp:
        if resp.status_code != 200:
            out["error"] = f"HTTP {resp.status_code}"
            return out
        for line in resp.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:") and event:
                data = json.loads(line[5:].strip())
                if event == "sql":
                    out["sql"] = data["sql"]
                elif event == "rows":
                    out["rows"] = data["rows"]
                elif event == "sql_rejected":
                    out["rejections"] += 1
                elif event == "error":
                    out["error"] = f"{data['stage']} : {data['message']}"
                elif event == "done":
                    out["kind"], out["timings"] = data["kind"], data["timings"]
                event = None
    out["client_total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--golden", default=str(ROOT / "data" / "text2sql_golden.json"))
    parser.add_argument("--pause", type=float, default=5.0, help="secondes entre deux questions (quota du LLM)")
    parser.add_argument("--only", nargs="*", help="identifiants à évaluer (t01 t02 ...)")
    parser.add_argument("--out", default=str(ROOT / "docs" / "eval_text2sql.json"))
    args = parser.parse_args()

    items = json.loads(Path(args.golden).read_text(encoding="utf-8"))["items"]
    if args.only:
        items = [it for it in items if it["id"] in set(args.only)]
    results = []
    with httpx.Client(timeout=httpx.Timeout(300.0, connect=5.0)) as client:
        for i, item in enumerate(items):
            if i:
                time.sleep(args.pause)
            got = ask(client, args.url, item["question"])
            if item["sql"] is None:
                correct = got["sql"] is None and got["error"] is None
                ref_rows = None
            else:
                ref = client.post(f"{args.url}/sql", json={"sql": item["sql"]})
                ref.raise_for_status()
                ref_rows = ref.json()["rows"]
                correct = got["rows"] is not None and same_result(got["rows"], ref_rows)
            results.append(
                {
                    "id": item["id"],
                    "question": item["question"],
                    "correct": correct,
                    "generated_sql": got["sql"],
                    "reference_sql": item["sql"],
                    "error": got["error"],
                    "rejections": got["rejections"],
                    "timings": got["timings"],
                    "client_total_ms": got.get("client_total_ms"),
                    "generated_rows": (got["rows"] or [])[:5],
                    "reference_rows": (ref_rows or [])[:5],
                }
            )
            mark = "OK  " if correct else "FAUX"
            print(
                f"{mark} {item['id']}  {item['question'][:70]}" + (f"  [{got['error']}]" if got["error"] else ""),
                flush=True,
            )

    n = len(results)
    n_ok = sum(r["correct"] for r in results)
    totals = [r["client_total_ms"] for r in results if r.get("client_total_ms")]
    ttfts = [r["timings"]["ttft_ms"] for r in results if r["timings"].get("ttft_ms")]
    summary = {
        "questions": n,
        "correct": n_ok,
        "execution_accuracy": round(n_ok / n, 3) if n else None,
        "ttft_ms_median": round(statistics.median(ttfts), 1) if ttfts else None,
        "total_ms_median": round(statistics.median(totals), 1) if totals else None,
        "total_ms_p95": round(statistics.quantiles(totals, n=20)[18], 1) if len(totals) >= 2 else None,
        "golden_validated_by_human": json.loads(Path(args.golden).read_text(encoding="utf-8")).get(
            "validated_by_human"
        ),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\nRésumé :", json.dumps(summary, ensure_ascii=False))
    print(f"Détail : {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
