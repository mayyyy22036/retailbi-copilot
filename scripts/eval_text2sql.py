"""Évalue l'exactitude d'exécution du Text-to-SQL sur data/text2sql_golden.json (API lancée au préalable).

Pour chaque question : le copilote génère et exécute son SQL (POST /chat/stream, mode auto), la requête de
référence est exécutée par POST /sql, puis on compare les deux résultats.
Comparaison stricte : mêmes lignes, sans tenir compte de l'ordre des lignes ni des colonnes, nombres arrondis à
3 chiffres significatifs. Une question « sans SQL attendu » est juste si aucune requête n'est produite.
Comparaison tolérante (en plus) : colonnes supplémentaires acceptées (ex. part_ca_pct) ; pour les items
« compare": "labels" », on compare l'ordre des libellés du classement.
Items « context » : questions précédentes posées dans la même conversation (session_id), non notées.
Items « compare": "followup" » : juste si une requête est produite et contient les filtres attendus.
Avant / après : python scripts/compare_eval.py docs/eval_text2sql_avant.json docs/eval_text2sql.json

    python scripts/eval_text2sql.py --pause 5
    python scripts/eval_text2sql.py --only t01 t03

Écrit docs/eval_text2sql.json. Les chiffres viennent de VOTRE machine : ne jamais les inventer.
"""

from __future__ import annotations

import argparse
import json
import re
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


def contains_result(generated: list[list], reference: list[list]) -> bool:
    """Juste en mode tolérant : mêmes lignes, et chaque colonne de la référence se retrouve dans le résultat généré.

    Le copilote a le droit d'ajouter des colonnes utiles (ex. part_ca_pct à côté du CA) : la mesure stricte les
    compte fausses, la mesure tolérante non. Les deux sont rapportées.
    """
    if len(generated) != len(reference):
        return False
    if not reference:
        return True
    n_ref, n_gen = len(reference[0]), len(generated[0]) if generated else 0

    def column(rows: list[list], j: int) -> list[str]:
        return sorted(repr(normalize_value(r[j])) for r in rows)

    used: set[int] = set()
    mapping: list[int] = []
    for j in range(n_ref):
        target = column(reference, j)
        match = next(
            (k for k in range(n_gen) if k not in used and column(generated, k) == target),
            None,
        )
        if match is None:
            return False
        used.add(match)
        mapping.append(match)
    projected = [[row[k] for k in mapping] for row in generated]
    return same_result(projected, reference)


def measures_match(generated: list[list], reference: list[list]) -> bool:
    """Chaque colonne NUMÉRIQUE de la référence se retrouve, dans le même ordre de lignes, dans le résultat."""
    if len(generated) != len(reference) or not reference:
        return len(generated) == len(reference)

    def col(rows: list[list], j: int) -> list[str]:
        return [repr(normalize_value(r[j])) for r in rows]

    numeric = [j for j in range(len(reference[0])) if all(isinstance(r[j], (int, float)) for r in reference)]
    width = len(generated[0])
    return all(any(col(generated, k) == col(reference, j) for k in range(width)) for j in numeric)


_TIME_HEADER = ("mois", "month", "annee", "year", "jour", "day", "semaine", "week", "trimestre", "quarter", "date")


def series_match(generated: list[list], reference: list[list], ref_columns: list[str] | None = None) -> bool:
    """Série dans le temps : mêmes valeurs mesurées, période par période, quel que soit le format du libellé
    de la période (« 1 » ou « 2019-01 »). Les colonnes de temps de la référence sont ignorées."""
    if len(generated) != len(reference) or not reference:
        return len(generated) == len(reference)

    def col(rows: list[list], j: int) -> list[str]:
        return [repr(normalize_value(r[j])) for r in rows]

    names = ref_columns or [""] * len(reference[0])
    numeric = [
        j
        for j in range(len(reference[0]))
        if all(isinstance(r[j], (int, float)) for r in reference) and not names[j].lower().startswith(_TIME_HEADER)
    ]
    width = len(generated[0])
    return bool(numeric) and all(any(col(generated, k) == col(reference, j) for k in range(width)) for j in numeric)


def labels_in_order(rows: list[list]) -> list[str]:
    """Premier libellé texte de chaque ligne, dans l'ordre (classements : « qui est 1er, 2e... »)."""
    return [next((str(v).strip() for v in row if isinstance(v, str)), "") for row in rows]


def ask(client: httpx.Client, url: str, question: str, session_id: str | None = None) -> dict:
    out = {
        "sql": None,
        "rows": None,
        "error": None,
        "rejections": 0,
        "kind": None,
        "timings": {},
    }
    event = None
    t0 = time.perf_counter()
    with client.stream("POST", f"{url}/chat/stream", json=payload(question, session_id)) as resp:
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
                    out["limit"], out["limit_reason"] = (
                        data.get("limit"),
                        data.get("limit_reason"),
                    )
                    out["period"] = data.get("period")
                elif event == "rows":
                    out["rows"] = data["rows"]
                    out["columns"] = data.get("columns")
                elif event == "sql_rejected":
                    out["rejections"] += 1
                elif event == "error":
                    out["error"] = f"{data['stage']} : {data['message']}"
                elif event == "done":
                    out["kind"], out["timings"] = data["kind"], data["timings"]
                    out["answer"] = data.get("answer")
                    out["engine"] = data.get("engine")
                event = None
    out["client_total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


def save(results: list[dict], args: argparse.Namespace) -> dict:
    """Écrit le fichier de résultats (appelé après CHAQUE question : un arrêt brutal ne perd rien)."""
    n = len(results)
    n_ok = sum(r["correct"] for r in results)
    n_tol = sum(r["correct_tolerant"] for r in results)
    totals = [r["client_total_ms"] for r in results if r.get("client_total_ms")]
    ttfts = [r["timings"]["ttft_ms"] for r in results if r["timings"].get("ttft_ms")]
    answered = [r for r in results if r.get("answer")]
    summary = {
        "questions": n,
        "correct": n_ok,
        "execution_accuracy": round(n_ok / n, 3) if n else None,
        "correct_tolerant": n_tol,
        "execution_accuracy_tolerant": round(n_tol / n, 3) if n else None,
        "questions_with_rejection": sum(1 for r in results if r["rejections"]),
        "sql_rejections_total": sum(r["rejections"] for r in results),
        "errors": sum(1 for r in results if r["error"]),
        # langage naturel : réponses qui citent encore un nom de colonne / table, « CA » ou une entité HTML
        "answers_with_db_jargon": sum(1 for r in answered if jargon(r["answer"])),
        "answers_checked": len(answered),
        "planner_share": round(sum(1 for r in results if r.get("engine") == "planner") / n, 3) if n else None,
        "ttft_ms_median": round(statistics.median(ttfts), 1) if ttfts else None,
        "total_ms_median": round(statistics.median(totals), 1) if totals else None,
        "total_ms_p95": round(statistics.quantiles(totals, n=20)[18], 1) if len(totals) >= 2 else None,
        "golden_validated_by_human": json.loads(Path(args.golden).read_text(encoding="utf-8")).get(
            "validated_by_human"
        ),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


def payload(question: str, session_id: str | None) -> dict:
    body: dict[str, str] = {"question": question, "mode": "auto"}
    if session_id:  # seulement pour les suites : l'ancienne API (sans session_id) refuserait le champ
        body["session_id"] = session_id
    return body


def ask_with_retry(client: httpx.Client, url: str, question: str, session_id: str | None = None) -> dict:
    """Une coupure réseau (API redémarrée, WinError 10054) ne doit pas arrêter toute l'évaluation."""
    for attempt in (1, 2):
        try:
            return ask(client, url, question, session_id)
        except httpx.HTTPError as exc:
            if attempt == 2:
                return {
                    "sql": None,
                    "rows": None,
                    "error": f"réseau : {type(exc).__name__} : {exc}",
                    "rejections": 0,
                    "kind": None,
                    "timings": {},
                }
            print(
                f"     coupure réseau ({type(exc).__name__}) : nouvel essai dans 15 s...",
                flush=True,
            )
            time.sleep(15)
    raise AssertionError("inaccessible")


def jargon(answer: str) -> list[str]:
    """Mots de la base restés dans la réponse (noms de colonnes ou de tables, « CA », entités HTML)."""
    try:
        sys.path.insert(0, str(ROOT))
        from app.services.glossary import leaked_terms
    except ImportError:  # ancien code (avant le glossaire) : liste minimale
        found = [
            w for w in ("colour_group_name", "product_type_name", "fact_sales", "date_key", "units") if w in answer
        ]
        return found + (["CA"] if re.search(r"\bCA\b", answer) else [])
    return leaked_terms(answer)


def reference(client: httpx.Client, url: str, sql: str) -> tuple[list[str], list[list]]:
    for attempt in (1, 2):
        try:
            resp = client.post(f"{url}/sql", json={"sql": sql})
            resp.raise_for_status()
            data = resp.json()
            return list(data.get("columns") or []), list(data["rows"])
        except httpx.TransportError:
            if attempt == 2:
                raise
            time.sleep(15)
    raise AssertionError("inaccessible")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--golden", default=str(ROOT / "data" / "text2sql_golden.json"))
    parser.add_argument(
        "--pause",
        type=float,
        default=5.0,
        help="secondes entre deux questions (quota du LLM)",
    )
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
            session_id = f"eval-{item['id']}-{int(time.time())}" if item.get("context") else None
            for previous in item.get("context", []):  # questions précédentes de la conversation (non notées)
                ask_with_retry(client, args.url, previous, session_id)
                time.sleep(args.pause)
            got = ask_with_retry(client, args.url, item["question"], session_id)
            if item.get("compare") == "followup":  # suite « analyse ces résultats » : approfondissement SQL attendu
                sql = got["sql"] or ""
                correct = tolerant = got["error"] is None and all(k in sql for k in item.get("must_contain", []))
                ref_rows = None
            elif item["sql"] is None:
                correct = tolerant = got["sql"] is None and got["error"] is None
                ref_rows = None
            else:
                ref_columns, ref_rows = reference(client, args.url, item["sql"])
                rows = got["rows"]
                correct = rows is not None and same_result(rows, ref_rows)
                if item.get("compare") == "series":  # série : valeurs période par période, libellé libre
                    tolerant = rows is not None and series_match(rows, ref_rows, ref_columns)
                elif item.get("compare") == "measures":  # comparaison : mêmes valeurs mesurées, libellés libres
                    tolerant = rows is not None and measures_match(rows, ref_rows)
                elif item.get("compare") == "labels":  # classement : on juge l'ordre des libellés
                    tolerant = rows is not None and labels_in_order(rows) == labels_in_order(ref_rows)
                else:
                    tolerant = rows is not None and contains_result(rows, ref_rows)
                tolerant = correct or tolerant
            results.append(
                {
                    "id": item["id"],
                    "question": item["question"],
                    "correct": correct,
                    "correct_tolerant": tolerant,
                    "limit": got.get("limit"),
                    "limit_reason": got.get("limit_reason"),
                    "period": got.get("period"),
                    "answer": got.get("answer"),
                    "engine": got.get("engine"),
                    "jargon": jargon(got.get("answer") or ""),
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
            mark = "OK  " if correct else ("OK~ " if tolerant else "FAUX")
            print(
                f"{mark} {item['id']}  {item['question'][:70]}" + (f"  [{got['error']}]" if got["error"] else ""),
                flush=True,
            )
            save(results, args)

    summary = save(results, args)
    print("\nRésumé :", json.dumps(summary, ensure_ascii=False))
    print(f"Détail : {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
