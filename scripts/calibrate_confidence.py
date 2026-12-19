"""Calibre la jauge de confiance du frontend sur le golden dataset (séance 5).

Pour chaque question du golden : recherche hybride réelle (bge-m3 + BM25 + RRF), puis score Cross-Encoder de
TOUS les candidats envoyés au reranker. Un candidat est « pertinent » s'il est un contexte de référence du golden
(ground_truth_contexts), ou un autre morceau de prose de la même section ; une ligne de tableau doit être
exactement la bonne ligne. On apprend ensuite une calibration de Platt
(2 paramètres) et on l'enregistre dans data/confidence_calibration.json, lu par l'API au démarrage.

Aucun appel LLM. Durée : ~1 min sur CPU (chargement des modèles compris).

    python scripts/calibrate_confidence.py
    python scripts/calibrate_confidence.py --dry-run      # affiche sans écrire le fichier
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from app.services.confidence import DEFAULT_PATH, MAX_SLOPE, auc, calibrate, fit_platt  # noqa: E402


def parent_of(chunk_id: str) -> str:
    """glossaire_kpi-s06-c01 -> glossaire_kpi-s06 ; dictionnaire_donnees-s04-row09 -> dictionnaire_donnees-s04."""
    return chunk_id.rsplit("-", 1)[0]


ROW_CHUNK = re.compile(r"-(row|l)\d+$")


def is_relevant(chunk_id: str, parent_id: str | None, gold_ids: set[str]) -> bool:
    """Pertinent = le chunk de référence lui-même, ou un autre morceau de PROSE de la même section.

    Une ligne de tableau (-rowNN, -lNNN) décrit UNE colonne : la ligne voisine de la même section n'est pas
    pertinente (ex. g01 : la colonne perceived_colour_master_name, pas la colonne d'à côté).
    """
    if chunk_id in gold_ids:
        return True
    if ROW_CHUNK.search(chunk_id):
        return False
    gold_prose_parents = {parent_of(g) for g in gold_ids if not ROW_CHUNK.search(g)}
    return (parent_id or parent_of(chunk_id)) in gold_prose_parents


def collect_pairs(engine, items: list[dict]) -> tuple[list[float], list[int], list[dict]]:
    """(score brut, pertinent ?) pour chaque candidat reranké de chaque question."""
    scores: list[float] = []
    labels: list[int] = []
    per_question: list[dict] = []
    for item in items:
        gold_ids = set(item.get("ground_truth_contexts", []))
        result = engine.retrieve(item["question"])
        cands = list(result.fused)
        raw = engine.reranker.predict([(item["question"], c.rerank_text) for c in cands]) if cands else []
        ranked = sorted(zip(raw, cands), key=lambda t: t[0], reverse=True)
        for s, c in ranked:
            scores.append(float(s))
            labels.append(1 if is_relevant(c.chunk_id, c.parent_id, gold_ids) else 0)
        top_s, top_c = ranked[0] if ranked else (float("nan"), None)
        per_question.append(
            {
                "id": item.get("id"),
                "type": item.get("type"),
                "top1": top_c.chunk_id if top_c else None,
                "top1_pertinent": bool(top_c and is_relevant(top_c.chunk_id, top_c.parent_id, gold_ids)),
                "top1_raw": float(top_s),
            }
        )
    return scores, labels, per_question


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--golden", type=Path, default=ROOT / "data" / "benchmark_golden.json")
    parser.add_argument("--out", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    from app.services.rag_engine import RAGEngine, load_golden

    items = load_golden(args.golden)
    print(f"Golden : {len(items)} questions ({args.golden.name})")
    engine = RAGEngine.from_env(with_llm=False)
    engine.corpus()
    scores, labels, per_q = collect_pairs(engine, items)
    n_pos, n_neg = sum(labels), len(labels) - sum(labels)
    print(f"Paires : {len(labels)} candidats, dont {n_pos} pertinents et {n_neg} non pertinents")
    if n_pos < 5:
        print("[ERREUR] moins de 5 candidats pertinents : vérifiez que les chunk_id du golden existent dans Qdrant.")
        return 1

    a, b = fit_platt(scores, labels)
    if not (0 < a <= MAX_SLOPE and abs(b) <= MAX_SLOPE):
        print(f"[ERREUR] calibration aberrante (a = {a:.4g}, b = {b:.4g}) : fichier non écrit. Envoyez cette sortie.")
        return 1
    cal = {"method": "platt", "a": a, "b": b}
    pos_raw = [s for s, y in zip(scores, labels) if y]
    neg_raw = [s for s, y in zip(scores, labels) if not y]
    pos_cal = [calibrate(s, cal) for s in pos_raw]
    neg_cal = [calibrate(s, cal) for s in neg_raw]
    report = {
        **cal,
        "reranker": getattr(engine.reranker, "name", "?"),
        "golden": args.golden.name,
        "date": dt.date.today().isoformat(),
        "n_pairs": len(labels),
        "n_pos": n_pos,
        "n_neg": n_neg,
        "auc_raw": round(auc(scores, labels), 4),
        "median_raw_pertinent": round(statistics.median(pos_raw), 4),
        "median_raw_non_pertinent": round(statistics.median(neg_raw), 4),
        "median_calibre_pertinent": round(statistics.median(pos_cal), 4),
        "median_calibre_non_pertinent": round(statistics.median(neg_cal), 4),
        "pertinents_au_dessus_0_70": round(sum(p >= 0.70 for p in pos_cal) / n_pos, 4),
        "non_pertinents_au_dessus_0_70": round(sum(p >= 0.70 for p in neg_cal) / n_neg, 4),
        "top1_pertinent": f"{sum(q['top1_pertinent'] for q in per_q if q['type'] != 'hors_corpus')}"
        f"/{sum(q['type'] != 'hors_corpus' for q in per_q)}",
        "note": "Platt sur logit(score brut). Labels : chunk exact pour les lignes de tableau, section parente pour la prose. Golden rédigé par l'assistant,"
        " à relire (validated_by_human). Petit échantillon : calibration indicative.",
    }

    print()
    print(f"AUC du reranker (brut)            : {report['auc_raw']}")
    print(
        f"Médiane brute     pertinent / non : {report['median_raw_pertinent']} / {report['median_raw_non_pertinent']}"
    )
    print(
        f"Médiane calibrée  pertinent / non : {report['median_calibre_pertinent']} / "
        f"{report['median_calibre_non_pertinent']}"
    )
    print(f"Pertinents >= 0,70 après calibration     : {report['pertinents_au_dessus_0_70']:.0%}")
    print(f"Non pertinents >= 0,70 après calibration : {report['non_pertinents_au_dessus_0_70']:.0%}")
    print(f"Top-1 pertinent (hors questions hors corpus) : {report['top1_pertinent']}")
    print(f"Calibration : a = {a:.4f}, b = {b:.4f}")
    print()
    print(f"{'question':8} {'top-1':38} {'pertinent':9} {'brut':>7} {'calibré':>8}")
    for q in per_q:
        print(
            f"{q['id']:8} {str(q['top1'])[:38]:38} {'oui' if q['top1_pertinent'] else 'non':9} "
            f"{q['top1_raw']:7.4f} {calibrate(q['top1_raw'], cal):8.2%}"
        )
    report["questions"] = per_q

    if args.dry_run:
        print("\n--dry-run : fichier non écrit.")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nÉcrit : {args.out.relative_to(ROOT)}  (relancez uvicorn pour qu'il soit pris en compte)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
