"""Remplit docs/fiche_evaluation_ia.md (modèle du prof, séance 3) avec les SEULES mesures réelles.

Sources : docs/demo_rerank.json (scripts/demo_rerank.py) et docs/eval_ragas.json
(scripts/evaluate_ragas.py). Une valeur absente est écrite « non mesuré », jamais inventée.
Les parties d'analyse (section 5) restent à rédiger par l'équipe.

Exemple :
    python scripts/fill_fiche.py --project "RetailBI-Copilot" --members "Prénom Nom, Prénom Nom"
""""""Remplit docs/fiche_evaluation_ia.md (modèle du prof, séance 3) avec les SEULES mesures réelles.

Sources : docs/demo_rerank.json (scripts/demo_rerank.py) et docs/eval_ragas.json
(scripts/evaluate_ragas.py). Une valeur absente est écrite « non mesuré », jamais inventée.
Les parties d'analyse (section 5) restent à rédiger par l'équipe.

Exemple :
    python scripts/fill_fiche.py --project "RetailBI-Copilot" --members "Prénom Nom, Prénom Nom"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NM = "non mesuré"

SLA = [  # (clé, libellé du modèle du prof, seuil en ms)
    ("encode_ms", "1. Encodage de la requête (Bi-Encoder)", 30),
    ("dense_ms", "2. Recherche Dense Qdrant (HNSW Top-20)", 40),
    ("sparse_ms", "3. Recherche Sparse BM25 (Top-20)", 15),
    ("rrf_ms", "4. Fusion par Rangs RRF", 5),
    ("rerank_ms", "5. Reranking Cross-Encoder (Top-5)", 150),
    ("ttft_ms", "6. Time-to-First-Token (TTFT) LLM", 600),
]


def load(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def num(value, digits: int = 2) -> str:
    return NM if value is None else f"{value:.{digits}f}"


def render(project: str, members: str, demo: dict | None, ragas: dict | None) -> str:
    embedder = (demo or {}).get("embedder") or os.getenv("EMBEDDING_MODEL_NAME") or "BAAI/bge-m3"
    reranker = (demo or {}).get("reranker") or "BAAI/bge-reranker-base"
    judge = (ragas or {}).get("judge") or NM
    out = [
        "# Fiche d'Évaluation MLOps & Benchmark RAG — Séance 3",
        "## Mesure Quantitative de la Qualité du Retrieval & de la Génération",
        "", "---", "", "### 1. Fiche d'Identité de l'Évaluation", "",
        f"- **Nom du Projet :** {project}",
        f"- **Membres de l'Équipe :** {members}",
        f"- **Modèle d'Embeddings (Bi-Encoder) :** `{embedder}`",
        f"- **Modèle de Reranking (Cross-Encoder) :** `{reranker}`",
        f"- **LLM Évaluateur (Judge) :** `{judge}`",
        "- **Chunking :** hybride (une ligne de tableau = un chunk, prose en Parent-Document 128/1024)",
        "", "---", "", "### 2. Tableau Comparatif : Impact du Reranker sur le Retrieval", "",
    ]
    row = None
    if demo and demo.get("showcase"):
        row = next(r for r in demo["rows"] if r["id"] == demo["showcase"])
    elif demo and demo.get("rows"):
        row = next((r for r in demo["rows"] if r["type"] == "piege_lexical"), demo["rows"][0])
    if row:
        out.append(f"**Question de Test :** « {row['question']} » ({row['id']})")
        out += ["", "| Rang | Document / Chunk ID (Recherche Dense Seule) | Score Cosine | "
                "Document / Chunk ID (Après Reranker Cross-Encoder) | Score Cross-Encoder |",
                "| :-: | :--- | :-: | :--- | :-: |"]
        for i in range(5):
            d = row["top5"]["dense"][i] if i < len(row["top5"]["dense"]) else None
            r = row["top5"]["reranked"][i] if i < len(row["top5"]["reranked"]) else None
            out.append(f"| **{i + 1}** | {d['chunk_id'] if d else ''} | {num(d['scores'].get('cosine'), 3) if d else ''} | "
                       f"{r['chunk_id'] if r else ''} | {num(r['scores'].get('cross'), 3) if r else ''} |")
        s = demo["summary"]
        out += ["", "**Analyse qualitative :**  ",
                f"Rang de la bonne réponse : {row['ranks']['dense'] or 'absente'} en dense seul, "
                f"{row['ranks']['reranked'] or 'absente'} après reranker. Sur {demo['n_questions']} questions du golden : "
                f"MRR@5 dense {s['dense']['mrr_at_5']:.2f}, hybride RRF {s['fused']['mrr_at_5']:.2f}, "
                f"hybride + reranker {s['reranked']['mrr_at_5']:.2f} ; Hit@1 {s['dense']['hit_at_1']:.0%} → "
                f"{s['reranked']['hit_at_1']:.0%}.",
                "*(À compléter par l'équipe : pourquoi le reranker a redressé — ou non — le classement.)*"]
        if not demo.get("showcase"):
            out.append("Aucune question du golden où le reranker corrige un mauvais premier rang dense.")
    else:
        out.append(f"**Question de Test :** {NM} (lancer `python scripts/demo_rerank.py`)")

    out += ["", "---", "", "### 3. Métriques d'Évaluation Ragas (Golden Dataset Benchmark)", "",
            "| ID Question | Question Posée | Faithfulness (Fidélité) $\\ge 0.85$ | Answer Relevance $\\ge 0.80$ | "
            "Context Recall $\\ge 0.80$ | Latence E2E (ms) |",
            "| :-: | :--- | :---: | :---: | :---: | :---: |"]
    rows = (ragas or {}).get("rows") or []
    for r in rows:
        out.append(f"| **{r['id']}** | {r['question']} | {num(r['faithfulness'])} | {num(r['answer_relevancy'])} | "
                   f"{num(r['context_recall'])} | {r['latency_first_token_ms']} |")
    if not rows:
        out.append(f"| — | {NM} (lancer `python scripts/evaluate_ragas.py`) | | | | |")
    m = (ragas or {}).get("means") or {}
    lat = (ragas or {}).get("latency_mean_ms") or {}
    out.append(f"| **MOYENNE** | **Score Global du Moteur** | **{num(m.get('faithfulness'))} / 1.00** | "
               f"**{num(m.get('answer_relevancy'))} / 1.00** | **{num(m.get('context_recall'))} / 1.00** | "
               f"**{num(lat.get('first_token_e2e_ms'), 0)} ms** |")
    out.append("")
    out.append("Latence E2E = temps jusqu'au premier mot affiché (retrieval + TTFT du LLM).")
    for r in (ragas or {}).get("refusals") or []:
        out.append(f"Question hors corpus {r['id']} (« {r['question']} ») : "
                   f"{'refus correct (« Le corpus ne permet pas de conclure. »)' if r['refused'] else 'pas de refus : hallucination à analyser'}.")

    out += ["", "---", "", "### 4. Décomposition Budgétaire de la Latence", "",
            "| Étape Technique du Pipeline RAG | Latence Mesurée (ms) | Seuil de Tolérance SLA (ms) | Statut |",
            "| :--- | :---: | :---: | :---: |"]
    source = lat or (demo or {}).get("latency_median_ms") or {}
    total = 0.0
    measured_all = True
    for key, label, sla in SLA:
        value = source.get(key)
        if value is None:
            measured_all = False
            out.append(f"| {label} | {NM} | $< {sla}$ ms | [ ] Validé [ ] Hors SLA |")
            continue
        total += value
        ok = value < sla
        out.append(f"| {label} | {value:.0f} | $< {sla}$ ms | [{'x' if ok else ' '}] Validé [{' ' if ok else 'x'}] Hors SLA |")
    if measured_all:
        out.append(f"| **LATENCE TOTALE AVANT AFFICHAGE** | {total:.0f} | **$< 1 000$ ms** | [{'x' if total < 1000 else ' '}] CONFORME |")
    else:
        out.append(f"| **LATENCE TOTALE AVANT AFFICHAGE** | {NM} | **$< 1 000$ ms** | [ ] CONFORME |")
    out.append("")
    out.append("Médianes sur CPU (machine de l'équipe), premier appel de chargement exclu. TTFT mesuré avec Groq (plan gratuit).")

    low = [r["id"] for r in rows if r["faithfulness"] is not None and r["faithfulness"] < 0.85]
    out += ["", "---", "", "### 5. Analyse des Échecs & Décisions MLOps", "",
            "1. **Cas d'hallucination détecté (si Faithfulness $< 0.85$) :**  ",
            (f"   Questions concernées : {', '.join(low)}. *(À rédiger : fait inventé et correction du prompt système.)*"
             if low else ("   Aucune question sous 0,85." if rows else f"   {NM}.")),
            "2. **Décision d'architecture prise :**  ",
            "   Chunking hybride (une ligne de tableau = un chunk, préfixée de sa table) pour que BM25 et le reranker "
            "trouvent les noms de colonnes exacts ; le LLM reçoit les sections parentes dédoublonnées (budget de 2 000 tokens). "
            "*(À compléter avec les chiffres mesurés.)*", ""]
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Remplit la fiche d'évaluation avec les mesures réelles.")
    parser.add_argument("--project", default="RetailBI-Copilot")
    parser.add_argument("--members", default="[à compléter]")
    parser.add_argument("--demo", type=Path, default=ROOT / "docs" / "demo_rerank.json")
    parser.add_argument("--ragas", type=Path, default=ROOT / "docs" / "eval_ragas.json")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "fiche_evaluation_ia.md")
    args = parser.parse_args()
    text = render(args.project, args.members, load(args.demo), load(args.ragas))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(f"Fiche écrite : {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())


from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NM = "non mesuré"

SLA = [  # (clé, libellé du modèle du prof, seuil en ms)
    ("encode_ms", "1. Encodage de la requête (Bi-Encoder)", 30),
    ("dense_ms", "2. Recherche Dense Qdrant (HNSW Top-20)", 40),
    ("sparse_ms", "3. Recherche Sparse BM25 (Top-20)", 15),
    ("rrf_ms", "4. Fusion par Rangs RRF", 5),
    ("rerank_ms", "5. Reranking Cross-Encoder (Top-5)", 150),
    ("ttft_ms", "6. Time-to-First-Token (TTFT) LLM", 600),
]


def load(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def num(value, digits: int = 2) -> str:
    return NM if value is None else f"{value:.{digits}f}"


def render(project: str, members: str, demo: dict | None, ragas: dict | None) -> str:
    embedder = (demo or {}).get("embedder") or os.getenv("EMBEDDING_MODEL_NAME") or "BAAI/bge-m3"
    reranker = (demo or {}).get("reranker") or "BAAI/bge-reranker-base"
    judge = (ragas or {}).get("judge") or NM
    out = [
        "# Fiche d'Évaluation MLOps & Benchmark RAG — Séance 3",
        "## Mesure Quantitative de la Qualité du Retrieval & de la Génération",
        "", "---", "", "### 1. Fiche d'Identité de l'Évaluation", "",
        f"- **Nom du Projet :** {project}",
        f"- **Membres de l'Équipe :** {members}",
        f"- **Modèle d'Embeddings (Bi-Encoder) :** `{embedder}`",
        f"- **Modèle de Reranking (Cross-Encoder) :** `{reranker}`",
        f"- **LLM Évaluateur (Judge) :** `{judge}`",
        "- **Chunking :** hybride (une ligne de tableau = un chunk, prose en Parent-Document 128/1024)",
        "", "---", "", "### 2. Tableau Comparatif : Impact du Reranker sur le Retrieval", "",
    ]
    row = None
    if demo and demo.get("showcase"):
        row = next(r for r in demo["rows"] if r["id"] == demo["showcase"])
    elif demo and demo.get("rows"):
        row = next((r for r in demo["rows"] if r["type"] == "piege_lexical"), demo["rows"][0])
    if row:
        out.append(f"**Question de Test :** « {row['question']} » ({row['id']})")
        out += ["", "| Rang | Document / Chunk ID (Recherche Dense Seule) | Score Cosine | "
                "Document / Chunk ID (Après Reranker Cross-Encoder) | Score Cross-Encoder |",
                "| :-: | :--- | :-: | :--- | :-: |"]
        for i in range(5):
            d = row["top5"]["dense"][i] if i < len(row["top5"]["dense"]) else None
            r = row["top5"]["reranked"][i] if i < len(row["top5"]["reranked"]) else None
            out.append(f"| **{i + 1}** | {d['chunk_id'] if d else ''} | {num(d['scores'].get('cosine'), 3) if d else ''} | "
                       f"{r['chunk_id'] if r else ''} | {num(r['scores'].get('cross'), 3) if r else ''} |")
        s = demo["summary"]
        out += ["", "**Analyse qualitative :**  ",
                f"Rang de la bonne réponse : {row['ranks']['dense'] or 'absente'} en dense seul, "
                f"{row['ranks']['reranked'] or 'absente'} après reranker. Sur {demo['n_questions']} questions du golden : "
                f"MRR@5 dense {s['dense']['mrr_at_5']:.2f}, hybride RRF {s['fused']['mrr_at_5']:.2f}, "
                f"hybride + reranker {s['reranked']['mrr_at_5']:.2f} ; Hit@1 {s['dense']['hit_at_1']:.0%} → "
                f"{s['reranked']['hit_at_1']:.0%}.",
                "*(À compléter par l'équipe : pourquoi le reranker a redressé — ou non — le classement.)*"]
        if not demo.get("showcase"):
            out.append("Aucune question du golden où le reranker corrige un mauvais premier rang dense.")
    else:
        out.append(f"**Question de Test :** {NM} (lancer `python scripts/demo_rerank.py`)")

    out += ["", "---", "", "### 3. Métriques d'Évaluation Ragas (Golden Dataset Benchmark)", "",
            "| ID Question | Question Posée | Faithfulness (Fidélité) $\\ge 0.85$ | Answer Relevance $\\ge 0.80$ | "
            "Context Recall $\\ge 0.80$ | Latence E2E (ms) |",
            "| :-: | :--- | :---: | :---: | :---: | :---: |"]
    rows = (ragas or {}).get("rows") or []
    for r in rows:
        out.append(f"| **{r['id']}** | {r['question']} | {num(r['faithfulness'])} | {num(r['answer_relevancy'])} | "
                   f"{num(r['context_recall'])} | {r['latency_first_token_ms']} |")
    if not rows:
        out.append(f"| — | {NM} (lancer `python scripts/evaluate_ragas.py`) | | | | |")
    m = (ragas or {}).get("means") or {}
    lat = (ragas or {}).get("latency_mean_ms") or {}
    out.append(f"| **MOYENNE** | **Score Global du Moteur** | **{num(m.get('faithfulness'))} / 1.00** | "
               f"**{num(m.get('answer_relevancy'))} / 1.00** | **{num(m.get('context_recall'))} / 1.00** | "
               f"**{num(lat.get('first_token_e2e_ms'), 0)} ms** |")
    out.append("")
    out.append("Latence E2E = temps jusqu'au premier mot affiché (retrieval + TTFT du LLM).")
    for r in (ragas or {}).get("refusals") or []:
        out.append(f"Question hors corpus {r['id']} (« {r['question']} ») : "
                   f"{'refus correct (« Le corpus ne permet pas de conclure. »)' if r['refused'] else 'pas de refus : hallucination à analyser'}.")

    out += ["", "---", "", "### 4. Décomposition Budgétaire de la Latence", "",
            "| Étape Technique du Pipeline RAG | Latence Mesurée (ms) | Seuil de Tolérance SLA (ms) | Statut |",
            "| :--- | :---: | :---: | :---: |"]
    source = lat or (demo or {}).get("latency_median_ms") or {}
    total = 0.0
    measured_all = True
    for key, label, sla in SLA:
        value = source.get(key)
        if value is None:
            measured_all = False
            out.append(f"| {label} | {NM} | $< {sla}$ ms | [ ] Validé [ ] Hors SLA |")
            continue
        total += value
        ok = value < sla
        out.append(f"| {label} | {value:.0f} | $< {sla}$ ms | [{'x' if ok else ' '}] Validé [{' ' if ok else 'x'}] Hors SLA |")
    if measured_all:
        out.append(f"| **LATENCE TOTALE AVANT AFFICHAGE** | {total:.0f} | **$< 1 000$ ms** | [{'x' if total < 1000 else ' '}] CONFORME |")
    else:
        out.append(f"| **LATENCE TOTALE AVANT AFFICHAGE** | {NM} | **$< 1 000$ ms** | [ ] CONFORME |")
    out.append("")
    out.append("Mesures moyennes sur CPU (machine de l'équipe), premier appel de chargement exclu.")

    low = [r["id"] for r in rows if r["faithfulness"] is not None and r["faithfulness"] < 0.85]
    out += ["", "---", "", "### 5. Analyse des Échecs & Décisions MLOps", "",
            "1. **Cas d'hallucination détecté (si Faithfulness $< 0.85$) :**  ",
            (f"   Questions concernées : {', '.join(low)}. *(À rédiger : fait inventé et correction du prompt système.)*"
             if low else ("   Aucune question sous 0,85." if rows else f"   {NM}.")),
            "2. **Décision d'architecture prise :**  ",
            "   Chunking hybride (une ligne de tableau = un chunk, préfixée de sa table) pour que BM25 et le reranker "
            "trouvent les noms de colonnes exacts ; le LLM reçoit les sections parentes dédoublonnées (budget de 2 000 tokens). "
            "*(À compléter avec les chiffres mesurés.)*", ""]
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Remplit la fiche d'évaluation avec les mesures réelles.")
    parser.add_argument("--project", default="RetailBI-Copilot")
    parser.add_argument("--members", default="[à compléter]")
    parser.add_argument("--demo", type=Path, default=ROOT / "docs" / "demo_rerank.json")
    parser.add_argument("--ragas", type=Path, default=ROOT / "docs" / "eval_ragas.json")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "fiche_evaluation_ia.md")
    args = parser.parse_args()
    text = render(args.project, args.members, load(args.demo), load(args.ragas))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(f"Fiche écrite : {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
