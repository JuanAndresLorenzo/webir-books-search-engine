"""Parsea el dump de works de Open Library y genera un JSONL con los libros que tienen descripción.

Cada línea del dump tiene 5 columnas separadas por tab:
    type  key  revision  last_modified  json

La salida es un archivo JSONL (un objeto JSON por línea) para poder leerlo
en streaming al indexar, sin cargar millones de registros en memoria.

Uso:
    python backend/parse_dump.py ol_dump_works_2026-09-30.txt books.jsonl
    python backend/parse_dump.py ol_dump_works_2026-09-30.txt books.jsonl --min-desc-chars 50
"""
import argparse
import json
import re
import sys
import time

# Definiciones de links estilo markdown que Open Library agrega al final de
# muchas descripciones, p. ej. "[1]: https://..." (ruido para los embeddings)
LINK_DEF_RE = re.compile(r"^\s*\[\d+\]:\s*\S+\s*$", re.MULTILINE)
# Referencias a esos links dentro del texto: "([source][1])" o "[texto][1]"
LINK_REF_RE = re.compile(r"\(\[([^\]]*)\]\[\d+\]\)|\[([^\]]*)\]\[\d+\]")
WHITESPACE_RE = re.compile(r"\s+")


def text_value(value):
    """Algunos campos de texto vienen como string y otros como {"type": "/type/text", "value": ...}."""
    if isinstance(value, dict):
        value = value.get("value")
    return value if isinstance(value, str) else None


def clean_description(text: str) -> str:
    text = LINK_DEF_RE.sub("", text)
    text = LINK_REF_RE.sub(lambda m: m.group(1) or m.group(2) or "", text)
    # Lo que viene después de una línea "----------" suele ser metadata de la fuente
    text = text.split("\n----------")[0]
    return WHITESPACE_RE.sub(" ", text).strip()


def string_list(values):
    if not isinstance(values, list):
        return []
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def author_keys(authors):
    keys = []
    for entry in authors if isinstance(authors, list) else []:
        author = entry.get("author") if isinstance(entry, dict) else None
        key = author.get("key") if isinstance(author, dict) else author
        if isinstance(key, str):
            keys.append(key.rsplit("/", 1)[-1])
    return keys


def build_book(work: dict, min_desc_chars: int):
    description = text_value(work.get("description"))
    if not description:
        return None
    description = clean_description(description)
    title = text_value(work.get("title"))
    if len(description) < min_desc_chars or not title:
        return None

    return {
        "id": work["key"].rsplit("/", 1)[-1],  # "/works/OL45804W" -> "OL45804W"
        "title": title.strip(),
        "description": description,
        "author_keys": author_keys(work.get("authors")),
        "subjects": string_list(work.get("subjects")),
        "subject_places": string_list(work.get("subject_places")),
        "subject_people": string_list(work.get("subject_people")),
        "subject_times": string_list(work.get("subject_times")),
        "first_publish_date": text_value(work.get("first_publish_date")),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dump", help="ruta al dump de works (.txt)")
    parser.add_argument("output", help="ruta del JSONL de salida")
    parser.add_argument("--min-desc-chars", type=int, default=20,
                        help="descarta descripciones más cortas que esto (default: 20)")
    args = parser.parse_args()

    start = time.time()
    total = written = errors = 0
    with open(args.dump, "rb") as dump, open(args.output, "w", encoding="utf-8") as out:
        for line in dump:
            total += 1
            if total % 1_000_000 == 0:
                print(f"{total:,} líneas | {written:,} libros | {time.time() - start:.0f}s", file=sys.stderr)

            # Filtro rápido antes de parsear: ~95% de las obras no tienen descripción
            if b'"description"' not in line:
                continue
            try:
                work = json.loads(line.split(b"\t", 4)[4])
                book = build_book(work, args.min_desc_chars)
            except (IndexError, ValueError, KeyError, TypeError):
                errors += 1
                continue
            if book:
                out.write(json.dumps(book, ensure_ascii=False) + "\n")
                written += 1

    print(f"Listo: {total:,} líneas leídas, {written:,} libros escritos, "
          f"{errors:,} líneas con error, {time.time() - start:.0f}s", file=sys.stderr)


if __name__ == "__main__":
    main()
