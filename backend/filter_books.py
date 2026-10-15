"""Filtra books.jsonl y deja solo los libros con descripción de hasta N caracteres.

Uso:
    python backend/filter_books.py books.jsonl books_short.jsonl
    python backend/filter_books.py books.jsonl books_short.jsonl --max-desc-chars 300
"""
import argparse
import json
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", help="JSONL de entrada (generado por parse_dump.py)")
    parser.add_argument("output", help="JSONL de salida")
    parser.add_argument("--max-desc-chars", type=int, default=500,
                        help="descarta descripciones más largas que esto (default: 500)")
    args = parser.parse_args()

    total = kept = 0
    with open(args.input, encoding="utf-8") as src, open(args.output, "w", encoding="utf-8") as out:
        for line in src:
            total += 1
            if len(json.loads(line)["description"]) <= args.max_desc_chars:
                out.write(line)
                kept += 1

    print(f"Listo: {kept:,} de {total:,} libros conservados, {total - kept:,} descartados.", file=sys.stderr)


if __name__ == "__main__":
    main()
