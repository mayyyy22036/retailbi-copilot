"""Chargement du corpus et découpage en chunks.

Quatre stratégies :
- ``parent_document`` : petits chunks (enfants) pour la recherche, section complète (parent)
  renvoyée au LLM. Les tableaux ne sont jamais coupés au milieu d'une ligne, et leur en-tête
  est répété quand un grand tableau est réparti sur plusieurs chunks.
- ``recursive`` : chunks de taille fixe parcourant tout le document, avec chevauchement.
- ``row`` : « une ligne = un chunk », au sens littéral. Chaque ligne non vide du texte devient
  un chunk (en markdown, un paragraphe tient sur une ligne). Une ligne de tableau est préfixée
  de son contexte (« Table articles, colonne colour_group_name (texte) : ... »), car seule elle
  perd le nom de sa table et de ses colonnes. Les blocs de code restent entiers.
- ``hybrid`` : les lignes de tableau comme dans ``row`` (un chunk par colonne du dictionnaire),
  la prose comme dans ``parent_document`` (enfants de child_size tokens).

Pour ``row`` et ``hybrid``, le parent (section complète renvoyée au LLM) est exactement celui
de ``parent_document`` : seuls les enfants, qui servent à la recherche, changent.

Les blocs de code et les tableaux sont atomiques tant qu'ils tiennent dans la taille visée.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .text import count_tokens, normalize_text

logger = logging.getLogger("rag_core.chunking")

SUPPORTED_EXTENSIONS = {".md", ".txt"}
STRATEGIES = ("parent_document", "recursive", "row", "hybrid")

_FRONT_MATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_H1_RE = re.compile(r"^#\s+(.+?)\s*$")
_H2_RE = re.compile(r"^##\s+(.+?)\s*$")
_TABLE_SEPARATOR_RE = re.compile(r"^\|(\s*:?-+:?\s*\|)+\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_TABLE_SECTION_RE = re.compile(r"^Table\s+`?([A-Za-z_][\w]*)`?")


# --------------------------------------------------------------------------- #
# Modèles de données
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Document:
    doc_id: str
    title: str
    source: str
    category: str
    type_objet: str
    table: str
    date: str
    body: str


@dataclass(frozen=True)
class Section:
    index: int          # numéro de section, à partir de 1 (sert de « page »)
    title: str
    text: str


@dataclass(frozen=True)
class Block:
    text: str
    kind: str           # "para" | "table" | "code" | "heading"

    @property
    def tokens(self) -> int:
        return count_tokens(self.text)


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    parent_id: str
    doc_id: str
    title: str
    source: str
    category: str
    type_objet: str
    table: str
    date: str
    section: str                 # section où commence le chunk
    sections: tuple[str, ...]    # toutes les sections dont le chunk contient du texte
    page: int
    content: str                 # texte du chunk (enfant)
    parent_content: str          # texte renvoyé au LLM (section complète)
    tokens: int
    strategy: str


@dataclass
class _Item:
    block: Block
    section: str
    section_index: int
    tokens: int = 0

    def __post_init__(self) -> None:
        self.tokens = self.block.tokens


# --------------------------------------------------------------------------- #
# Chargement du corpus
# --------------------------------------------------------------------------- #
def load_document(path: Path) -> Document:
    """Lit un fichier .md ou .txt, avec front matter YAML optionnel."""
    raw = normalize_text(path.read_text(encoding="utf-8"))
    meta: dict = {}
    body = raw
    match = _FRONT_MATTER_RE.match(raw)
    if match:
        try:
            meta = yaml.safe_load(match.group(1)) or {}
        except yaml.YAMLError as exc:
            raise ValueError(f"front matter YAML invalide : {exc}") from exc
        if not isinstance(meta, dict):
            raise ValueError("le front matter doit être un dictionnaire clé: valeur")
        body = raw[match.end():]

    title = str(meta.get("title") or "")
    if not title:
        for line in body.split("\n"):
            h1 = _H1_RE.match(line)
            if h1:
                title = h1.group(1)
                break
    return Document(
        doc_id=str(meta.get("doc_id") or path.stem),
        title=title or path.stem,
        source=path.name,
        category=str(meta.get("category") or "general"),
        type_objet=str(meta.get("type_objet") or ""),
        table=str(meta.get("table") or ""),
        date=str(meta.get("date") or ""),
        body=body.strip(),
    )


def load_corpus(input_dir: Path) -> tuple[list[Document], list[tuple[str, str]]]:
    """Charge tous les documents d'un dossier.

    Retourne (documents, ignorés) où ``ignorés`` liste (fichier, raison). Un fichier illisible
    ou invalide est ignoré avec un avertissement, il n'interrompt pas l'ingestion.
    """
    if not input_dir.exists():
        raise FileNotFoundError(f"Dossier introuvable : {input_dir}")

    documents: list[Document] = []
    skipped: list[tuple[str, str]] = []
    seen: dict[str, str] = {}
    for path in sorted(p for p in input_dir.rglob("*") if p.is_file()):
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            skipped.append((path.name, "extension non textuelle"))
            continue
        try:
            doc = load_document(path)
        except (UnicodeDecodeError, ValueError, OSError) as exc:
            logger.warning("Fichier ignoré (%s) : %s", path.name, exc)
            skipped.append((path.name, str(exc)))
            continue
        if not doc.body:
            skipped.append((path.name, "fichier vide"))
            continue
        if doc.doc_id in seen:
            raise ValueError(
                f"doc_id '{doc.doc_id}' en double : {seen[doc.doc_id]} et {path.name}"
            )
        seen[doc.doc_id] = path.name
        documents.append(doc)
    return documents, skipped


# --------------------------------------------------------------------------- #
# Sections et blocs
# --------------------------------------------------------------------------- #
def split_sections(body: str) -> list[Section]:
    """Découpe le corps en sections de niveau 2 (`## Titre`).

    Le texte avant le premier `##` forme une section « Introduction » (titre H1 retiré).
    Les lignes `##` situées dans un bloc de code ne sont pas des titres.
    """
    sections: list[Section] = []
    title = "Introduction"
    buffer: list[str] = []
    in_fence = False

    def flush() -> None:
        lines = buffer if title != "Introduction" else [ln for ln in buffer if not _H1_RE.match(ln)]
        text = "\n".join(lines).strip()
        if text:
            sections.append(Section(index=len(sections) + 1, title=title, text=text))

    for line in body.split("\n"):
        if line.strip().startswith("```"):
            in_fence = not in_fence
        heading = None if in_fence else _H2_RE.match(line)
        if heading:
            flush()
            title = heading.group(1)
            buffer = []
        else:
            buffer.append(line)
    flush()
    return sections


def split_blocks(text: str) -> list[Block]:
    """Découpe un texte en blocs : paragraphes, tableaux et blocs de code (atomiques)."""
    blocks: list[Block] = []
    buffer: list[str] = []
    kind: str | None = None
    in_fence = False

    def flush() -> None:
        nonlocal buffer, kind
        if buffer:
            blocks.append(Block("\n".join(buffer), kind or "para"))
        buffer, kind = [], None

    for line in text.split("\n"):
        stripped = line.strip()
        if in_fence:
            buffer.append(line)
            if stripped.startswith("```"):
                in_fence = False
                flush()
            continue
        if stripped.startswith("```"):
            flush()
            in_fence, kind = True, "code"
            buffer.append(line)
            continue
        if not stripped:
            flush()
            continue
        if stripped.startswith("|"):
            if kind != "table":
                flush()
                kind = "table"
            buffer.append(line)
            continue
        if kind == "table":
            flush()
        kind = kind or "para"
        buffer.append(line)
    flush()
    return blocks


def split_table(block: Block, max_tokens: int) -> list[Block]:
    """Répartit un grand tableau en plusieurs blocs, en répétant l'en-tête et le séparateur."""
    lines = block.text.split("\n")
    if len(lines) >= 2 and _TABLE_SEPARATOR_RE.match(lines[1].strip()):
        header, rows = lines[:2], lines[2:]
    else:
        header, rows = [], lines
    header_tokens = count_tokens("\n".join(header))

    pieces: list[list[str]] = []
    current: list[str] = []
    current_tokens = header_tokens
    for row in rows:
        row_tokens = count_tokens(row)
        if current and current_tokens + row_tokens > max_tokens:
            pieces.append(header + current)
            current, current_tokens = [], header_tokens
        current.append(row)
        current_tokens += row_tokens
    if current:
        pieces.append(header + current)
    return [Block("\n".join(piece), "table") for piece in pieces]


def split_long_text(text: str, max_tokens: int) -> list[str]:
    """Découpe un long paragraphe : par lignes, puis par phrases, puis par mots en dernier recours."""
    units: list[tuple[str, bool]] = []   # (texte, commence sur une nouvelle ligne)
    for line_no, line in enumerate(text.split("\n")):
        for sentence_no, sentence in enumerate(_SENTENCE_SPLIT_RE.split(line)):
            if sentence.strip():
                units.append((sentence.strip(), line_no > 0 and sentence_no == 0))

    expanded: list[tuple[str, bool]] = []
    for unit, new_line in units:
        if count_tokens(unit) <= max_tokens:
            expanded.append((unit, new_line))
            continue
        words, current = unit.split(" "), []
        first = True
        for word in words:
            candidate = " ".join([*current, word])
            if current and count_tokens(candidate) > max_tokens:
                expanded.append((" ".join(current), new_line and first))
                first, current = False, [word]
            else:
                current.append(word)
        if current:
            expanded.append((" ".join(current), new_line and first))

    pieces: list[str] = []
    current_text = ""
    for unit, new_line in expanded:
        joined = unit if not current_text else current_text + ("\n" if new_line else " ") + unit
        if current_text and count_tokens(joined) > max_tokens:
            pieces.append(current_text)
            current_text = unit
        else:
            current_text = joined
    if current_text:
        pieces.append(current_text)
    return pieces


def _expand(blocks: list[Block], max_tokens: int) -> list[Block]:
    """Fait tenir chaque bloc dans max_tokens quand c'est possible (le code reste atomique)."""
    expanded: list[Block] = []
    for block in blocks:
        if block.tokens <= max_tokens or block.kind in ("code", "heading"):
            expanded.append(block)
        elif block.kind == "table":
            expanded.extend(split_table(block, max_tokens))
        else:
            expanded.extend(Block(text, "para") for text in split_long_text(block.text, max_tokens))
    return expanded


def _pack(items: list[_Item], max_tokens: int, overlap_tokens: int) -> list[list[_Item]]:
    """Regroupe des blocs en chunks d'au plus max_tokens, avec un chevauchement de paragraphes.

    - Un titre n'est jamais laissé seul en fin de chunk : il passe avec le contenu qui le suit.
    - Le chevauchement ne reprend que des paragraphes (ni tableau, ni code, ni titre).
    """
    groups: list[list[_Item]] = []
    current: list[_Item] = []
    current_tokens = 0
    for item in items:
        if current and current_tokens + item.tokens > max_tokens:
            moved: list[_Item] = []
            if current[-1].block.kind == "heading" and len(current) > 1:
                moved = [current.pop()]
            groups.append(current)

            carry: list[_Item] = []
            carried = 0
            if overlap_tokens > 0:
                for previous in reversed(current):
                    if previous.block.kind != "para" or carried + previous.tokens > overlap_tokens:
                        break
                    carry.insert(0, previous)
                    carried += previous.tokens
            moved_tokens = sum(m.tokens for m in moved)
            if carry and carried + moved_tokens + item.tokens > max_tokens:
                carry, carried = [], 0
            current = carry + moved
            current_tokens = carried + moved_tokens
        current.append(item)
        current_tokens += item.tokens
    if current:
        groups.append(current)
    return groups


def _join(items: list[_Item]) -> str:
    return "\n\n".join(item.block.text for item in items)


# --------------------------------------------------------------------------- #
# Stratégies
# --------------------------------------------------------------------------- #
def _parent_document_chunks(
    doc: Document, sections: list[Section], child_size: int, parent_size: int, overlap: int
) -> list[Chunk]:
    label = f"parent_document-c{child_size}-p{parent_size}"
    chunks: list[Chunk] = []
    for section in sections:
        blocks = _expand(split_blocks(section.text), parent_size)
        parent_items = [_Item(b, section.title, section.index) for b in blocks]
        parents = _pack(parent_items, parent_size, 0)
        for parent_no, parent_group in enumerate(parents, start=1):
            parent_id = f"{doc.doc_id}-s{section.index:02d}"
            if len(parents) > 1:
                parent_id += f"p{parent_no}"
            parent_text = f"## {section.title}\n\n{_join(parent_group)}"

            child_blocks = _expand([i.block for i in parent_group], child_size)
            child_items = [_Item(b, section.title, section.index) for b in child_blocks]
            for child_no, child_group in enumerate(_pack(child_items, child_size, overlap), start=1):
                text = _join(child_group)
                chunks.append(
                    Chunk(
                        chunk_id=f"{parent_id}-c{child_no:02d}",
                        parent_id=parent_id,
                        doc_id=doc.doc_id,
                        title=doc.title,
                        source=doc.source,
                        category=doc.category,
                        type_objet=doc.type_objet,
                        table=doc.table,
                        date=doc.date,
                        section=section.title,
                        sections=(section.title,),
                        page=section.index,
                        content=text,
                        parent_content=parent_text,
                        tokens=count_tokens(text),
                        strategy=label,
                    )
                )
    return chunks


def _recursive_chunks(doc: Document, sections: list[Section], size: int, overlap: int) -> list[Chunk]:
    label = f"recursive-c{size}"
    items: list[_Item] = []
    for section in sections:
        items.append(_Item(Block(f"## {section.title}", "heading"), section.title, section.index))
        items.extend(
            _Item(b, section.title, section.index)
            for b in _expand(split_blocks(section.text), size)
        )

    chunks: list[Chunk] = []
    for number, group in enumerate(_pack(items, size, overlap), start=1):
        text = _join(group)
        covered = tuple(dict.fromkeys(item.section for item in group))
        chunk_id = f"{doc.doc_id}-r{number:03d}"
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                parent_id=chunk_id,
                doc_id=doc.doc_id,
                title=doc.title,
                source=doc.source,
                category=doc.category,
                type_objet=doc.type_objet,
                table=doc.table,
                date=doc.date,
                section=group[0].section,
                sections=covered,
                page=group[0].section_index,
                content=text,
                parent_content=text,
                tokens=count_tokens(text),
                strategy=label,
            )
        )
    return chunks


# --------------------------------------------------------------------------- #
# « Une ligne = un chunk » (stratégies row et hybrid)
# --------------------------------------------------------------------------- #
def _cells(line: str) -> list[str]:
    """Cellules d'une ligne de tableau markdown, sans les backticks."""
    inner = line.strip().strip("|")
    return [cell.strip().replace("`", "") for cell in inner.split("|")]


def table_name_for(section_title: str) -> str:
    """Nom de table déduit du titre de section (« Table articles » -> « articles »), sinon ''."""
    match = _TABLE_SECTION_RE.match(section_title)
    return match.group(1) if match else ""


def table_rows(block: Block, context: str) -> list[str]:
    """Transforme chaque ligne de données d'un tableau en une phrase autonome.

    ``| `colour_group_name` | texte | Libellé... |`` sous l'en-tête ``Colonne | Type | Description``
    devient « Table articles, colonne colour_group_name (texte) : Libellé... ».
    L'en-tête et la ligne de séparation ne produisent pas de chunk.
    """
    lines = [ln for ln in block.text.split("\n") if ln.strip()]
    if len(lines) >= 2 and _TABLE_SEPARATOR_RE.match(lines[1].strip()):
        header, rows = _cells(lines[0]), lines[2:]
    else:
        header, rows = [], lines

    sentences: list[str] = []
    for row in rows:
        values = _cells(row)
        if not header or len(values) != len(header):
            sentences.append(f"{context} : {' | '.join(values)}")
            continue
        keys = [h.lower() for h in header]
        rest = list(zip(keys[1:], values[1:]))
        if [k for k, _ in rest] == ["type", "description"]:
            detail = f"({values[1]}) : {values[2]}"
        else:
            detail = ": " + " ; ".join(f"{k} : {v}" for k, v in rest)
        sentences.append(f"{context}, {keys[0]} {values[0]} {detail}".rstrip())
    return sentences


def _line_chunks(
    doc: Document, sections: list[Section], child_size: int, parent_size: int, overlap: int, mode: str
) -> list[Chunk]:
    """Stratégies ``row`` (tout ligne par ligne) et ``hybrid`` (tableaux ligne par ligne, prose en enfants)."""
    label = "row" if mode == "row" else f"hybrid-c{child_size}-p{parent_size}"
    chunks: list[Chunk] = []

    for section in sections:
        table = table_name_for(section.title)
        context = f"Table {table}" if table else f"{doc.title} > {section.title}"
        blocks = _expand(split_blocks(section.text), parent_size)
        parents = _pack([_Item(b, section.title, section.index) for b in blocks], parent_size, 0)

        for parent_no, parent_group in enumerate(parents, start=1):
            parent_id = f"{doc.doc_id}-s{section.index:02d}"
            if len(parents) > 1:
                parent_id += f"p{parent_no}"
            parent_text = f"## {section.title}\n\n{_join(parent_group)}"
            has_table = any(i.block.kind == "table" for i in parent_group)

            # (identifiant, texte, table du payload)
            pieces: list[tuple[str, str, str]] = []
            if mode == "hybrid" and not has_table:
                # Section sans tableau : mêmes enfants (et mêmes chunk_id) que parent_document.
                child_blocks = _expand([i.block for i in parent_group], child_size)
                child_items = [_Item(b, section.title, section.index) for b in child_blocks]
                for no, group in enumerate(_pack(child_items, child_size, overlap), start=1):
                    pieces.append((f"{parent_id}-c{no:02d}", _join(group), doc.table))
            elif mode == "hybrid":
                prose: list[_Item] = []
                row_no = txt_no = 0

                def flush_prose() -> None:
                    nonlocal prose, txt_no
                    if not prose:
                        return
                    expanded = _expand([i.block for i in prose], child_size)
                    items = [_Item(b, section.title, section.index) for b in expanded]
                    for group in _pack(items, child_size, overlap):
                        txt_no += 1
                        pieces.append((f"{parent_id}-txt{txt_no:02d}", _join(group), doc.table))
                    prose = []

                for item in parent_group:
                    if item.block.kind == "table":
                        flush_prose()
                        for sentence in table_rows(item.block, context):
                            row_no += 1
                            pieces.append((f"{parent_id}-row{row_no:02d}", sentence, table or doc.table))
                    else:
                        prose.append(item)
                flush_prose()
            else:  # row : chaque ligne non vide est un chunk
                line_no = 0
                for item in parent_group:
                    block = item.block
                    if block.kind == "table":
                        texts = [(t, table or doc.table) for t in table_rows(block, context)]
                    elif block.kind == "code":
                        texts = [(block.text, doc.table)]
                    else:
                        texts = [(ln.strip(), doc.table) for ln in block.text.split("\n") if ln.strip()]
                    for text, tbl in texts:
                        line_no += 1
                        pieces.append((f"{parent_id}-l{line_no:03d}", text, tbl))

            for chunk_id, text, tbl in pieces:
                chunks.append(
                    Chunk(
                        chunk_id=chunk_id,
                        parent_id=parent_id,
                        doc_id=doc.doc_id,
                        title=doc.title,
                        source=doc.source,
                        category=doc.category,
                        type_objet=doc.type_objet,
                        table=tbl,
                        date=doc.date,
                        section=section.title,
                        sections=(section.title,),
                        page=section.index,
                        content=text,
                        parent_content=parent_text,
                        tokens=count_tokens(text),
                        strategy=label,
                    )
                )
    return chunks


def chunk_document(
    doc: Document,
    strategy: str = "parent_document",
    child_size: int = 128,
    parent_size: int = 1024,
    overlap: int = 16,
) -> list[Chunk]:
    """Découpe un document selon la stratégie demandée.

    ``row`` ignore child_size et overlap (une ligne = un chunk, quelle que soit sa longueur) ;
    parent_size sert, comme pour les autres, à construire le parent renvoyé au LLM.
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"Stratégie inconnue '{strategy}'. Choix : {', '.join(STRATEGIES)}")
    if child_size < 16:
        raise ValueError("child_size doit valoir au moins 16 tokens")
    if strategy in ("parent_document", "hybrid") and parent_size < child_size:
        raise ValueError("parent_size doit être supérieur ou égal à child_size")
    sections = split_sections(doc.body)
    if strategy == "parent_document":
        return _parent_document_chunks(doc, sections, child_size, parent_size, overlap)
    if strategy in ("row", "hybrid"):
        return _line_chunks(doc, sections, child_size, parent_size, overlap, strategy)
    return _recursive_chunks(doc, sections, child_size, overlap)


def embedding_text(chunk: Chunk) -> str:
    """Texte réellement vectorisé : le contenu précédé de son contexte (document et section)."""
    return f"{chunk.title} > {chunk.section}\n{chunk.content}"


def chunk_stats(chunks: list[Chunk], child_size: int) -> dict:
    """Statistiques pour justifier la taille de chunk en démonstration."""
    if not chunks:
        return {"chunks": 0}
    sizes = sorted(c.tokens for c in chunks)
    p95 = sizes[min(len(sizes) - 1, int(0.95 * len(sizes)))]
    by_category: dict[str, int] = {}
    for chunk in chunks:
        by_category[chunk.category] = by_category.get(chunk.category, 0) + 1
    return {
        "chunks": len(chunks),
        "parents": len({c.parent_id for c in chunks}),
        "documents": len({c.doc_id for c in chunks}),
        "tokens_min": sizes[0],
        "tokens_mean": round(sum(sizes) / len(sizes), 1),
        "tokens_p95": p95,
        "tokens_max": sizes[-1],
        "oversized": sum(1 for s in sizes if s > child_size),
        "by_category": by_category,
    }
