"""Tests du chargement du corpus et du chunking (aucun modèle, aucun réseau)."""

import json
from pathlib import Path

import pytest

from rag_core.chunking import (
    Block,
    chunk_document,
    chunk_stats,
    load_corpus,
    load_document,
    split_blocks,
    split_sections,
    split_table,
)
from rag_core.text import count_tokens, normalize_text

ROOT = Path(__file__).resolve().parents[1]
CORPUS_DIR = ROOT / "data" / "raw" / "corpus"
QUESTIONS = ROOT / "data" / "eval" / "benchmark_questions.jsonl"
REQUIRED_PAYLOAD_KEYS = {"doc_id", "source", "page", "category", "content"}   # imposé par la S2


@pytest.fixture(scope="module")
def corpus():
    documents, _ = load_corpus(CORPUS_DIR)
    return documents


def test_normalize_replaces_nbsp_and_keeps_tables_and_code():
    raw = "Texte avec   espaces multiples\r\n\r\n\r\n\r\n| a  |  b |\n```\nx   =   1\n```\n"
    out = normalize_text(raw)
    assert " " not in out and " " not in out
    assert "avec espaces multiples" in out
    assert "| a  |  b |" in out            # tableau intact
    assert "x   =   1" in out              # code intact
    assert "\n\n\n" not in out


def test_split_sections_ignores_headings_inside_code_fences():
    body = "# Titre\n\nIntro.\n\n## Vraie section\n\ntexte\n\n```\n## faux titre\n```\n\n## Autre\n\nfin"
    titles = [s.title for s in split_sections(body)]
    assert titles == ["Introduction", "Vraie section", "Autre"]


def test_big_table_is_split_by_rows_with_header_repeated():
    rows = "\n".join(f"| `col_{i}` | texte | Description de la colonne numéro {i}. |" for i in range(30))
    table = Block("| Colonne | Type | Description |\n| --- | --- | --- |\n" + rows, "table")
    pieces = split_table(table, max_tokens=80)
    assert len(pieces) > 1
    for piece in pieces:
        lines = piece.text.split("\n")
        assert lines[0].startswith("| Colonne") and lines[1].startswith("| ---")   # en-tête répété
        assert all(line.rstrip().endswith("|") for line in lines)                   # aucune ligne coupée
    assert sum(len(p.text.split("\n")) - 2 for p in pieces) == 30                    # aucune ligne perdue


def test_blocks_keep_table_and_code_atomic():
    blocks = split_blocks("Intro\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n```\ncode\n\nencore\n```\n\nFin")
    assert [b.kind for b in blocks] == ["para", "table", "code", "para"]


def test_corpus_loads_three_documents_with_metadata(corpus):
    assert {d.doc_id for d in corpus} == {"glossaire_kpi", "dictionnaire_donnees", "regles_metier"}
    assert {d.category for d in corpus} == {"glossaire", "dictionnaire", "regles"}


def test_parent_document_children_respect_size_and_payload_keys(corpus):
    for doc in corpus:
        chunks = chunk_document(doc, "parent_document", child_size=128, parent_size=1024, overlap=16)
        assert chunks
        for chunk in chunks:
            assert chunk.tokens <= 128, f"{chunk.chunk_id} dépasse la taille cible"
            values = {"doc_id": chunk.doc_id, "source": chunk.source, "page": chunk.page,
                      "category": chunk.category, "content": chunk.content}
            assert REQUIRED_PAYLOAD_KEYS <= values.keys() and all(v not in ("", None) for v in values.values())
            assert chunk.parent_content.startswith("## ")


def test_chunk_ids_are_unique_and_deterministic(corpus):
    first = [c.chunk_id for d in corpus for c in chunk_document(d)]
    second = [c.chunk_id for d in corpus for c in chunk_document(d)]
    assert first == second
    assert len(first) == len(set(first))


def test_no_table_row_is_ever_cut(corpus):
    for strategy in ("parent_document", "recursive"):
        for doc in corpus:
            for chunk in chunk_document(doc, strategy, child_size=128, parent_size=1024, overlap=16):
                for line in chunk.content.split("\n"):
                    if line.startswith("|"):
                        assert line.rstrip().endswith("|"), f"ligne de tableau coupée dans {chunk.chunk_id}"


def test_recursive_never_ends_with_an_orphan_heading(corpus):
    for doc in corpus:
        for size in (64, 128, 256):
            for chunk in chunk_document(doc, "recursive", child_size=size, overlap=16):
                last_line = chunk.content.rstrip().split("\n")[-1]
                assert not last_line.startswith("## "), f"titre orphelin en fin de {chunk.chunk_id}"


def test_smaller_size_gives_more_chunks(corpus):
    doc = next(d for d in corpus if d.doc_id == "glossaire_kpi")
    small = len(chunk_document(doc, "recursive", child_size=64, overlap=8))
    large = len(chunk_document(doc, "recursive", child_size=512, overlap=8))
    assert small > large


def test_chunk_stats(corpus):
    chunks = [c for d in corpus for c in chunk_document(d)]
    stats = chunk_stats(chunks, 128)
    assert stats["chunks"] == len(chunks) and stats["documents"] == 3
    assert stats["tokens_max"] <= 128 and stats["oversized"] == 0


def test_invalid_parameters_are_rejected(corpus):
    with pytest.raises(ValueError):
        chunk_document(corpus[0], "inconnue")
    with pytest.raises(ValueError):
        chunk_document(corpus[0], "parent_document", child_size=256, parent_size=128)


def test_load_corpus_skips_bad_files_without_crashing(tmp_path):
    (tmp_path / "bon.md").write_text("---\ndoc_id: bon\n---\n\n# T\n\n## S\n\ntexte utile\n", encoding="utf-8")
    (tmp_path / "illisible.md").write_bytes(b"\xff\xfe\x00 pas de l'utf-8 \xff")
    (tmp_path / "yaml_casse.md").write_text("---\ndoc_id: [oups\n---\n\ncorps\n", encoding="utf-8")
    (tmp_path / "vide.md").write_text("   \n", encoding="utf-8")
    (tmp_path / "donnees.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    documents, skipped = load_corpus(tmp_path)
    assert [d.doc_id for d in documents] == ["bon"]
    assert {name for name, _ in skipped} == {"illisible.md", "yaml_casse.md", "vide.md", "donnees.csv"}


def test_duplicate_doc_id_is_an_error(tmp_path):
    for name in ("a.md", "b.md"):
        (tmp_path / name).write_text("---\ndoc_id: pareil\n---\n\n## S\n\ntexte\n", encoding="utf-8")
    with pytest.raises(ValueError, match="en double"):
        load_corpus(tmp_path)


def test_missing_directory_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_corpus(tmp_path / "absent")


def test_benchmark_gold_sections_exist_in_corpus(corpus):
    """Chaque section de référence des questions doit exister, sinon le benchmark est faux."""
    sections = {(d.doc_id, s.title) for d in corpus for s in split_sections(d.body)}
    questions = [json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(questions) == 10
    for question in questions:
        assert question["gold"], question["id"]
        for gold in question["gold"]:
            assert (gold["doc_id"], gold["section"]) in sections, f"{question['id']} : section de référence introuvable"


def test_count_tokens_is_monotonic():
    assert count_tokens("") == 0
    assert count_tokens("un deux") < count_tokens("un deux, trois.")


def test_load_document_reads_front_matter(tmp_path):
    path = tmp_path / "x.md"
    path.write_text("---\ndoc_id: abc\ncategory: test\ndate: 2026-11-21\ntable: null\n---\n\n# Mon titre\n\n## A\n\nx\n", encoding="utf-8")
    doc = load_document(path)
    assert (doc.doc_id, doc.category, doc.date, doc.table, doc.title) == ("abc", "test", "2026-11-21", "", "Mon titre")
