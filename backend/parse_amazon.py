"""Parsea el dump meta_Books de Amazon Reviews 2023 y genera un JSONL con los libros a indexar.

Se queda con los libros en inglés con sinopsis, con al menos N reseñas y fuera de las
categorías técnicas o de manuales, y saca de las sinopsis el marketing (citas de críticas,
"#1 NEW YORK TIMES BESTSELLER",...)

Une las ediciones de un mismo libro y toma cada dato de la edición que mejor lo tiene. 
La salida queda ordenada por cantidad de reseñas

El dump se lee comprimido, en streaming: no hace falta descomprimirlo.

Como usarlo:
    python backend/parse_amazon.py meta_Books.jsonl.gz amazon.jsonl
    python backend/parse_amazon.py meta_Books.jsonl.gz amazon.jsonl --min-ratings 50
"""
import argparse
import gzip
import html
import json
import re
import sys
import time

# Categorias que no aportan a la búsqueda
EXCLUDED_CATEGORIES = {
    "New, Used & Rental Textbooks", "Calendars", "Reference", "Crafts, Hobbies & Home",
    "Cookbooks, Food & Wine", "Computers & Technology", "Engineering & Transportation",
    "Medical Books", "Law", "Education & Teaching", "Test Preparation", "Business & Money",
    "Science & Math", "Health, Fitness & Dieting", "Arts & Photography",
}

# Subcategorías que no dicen nada
GENERIC_GENRES = {"Genre Fiction", "United States"}
# Si la sinopsis de la edición principal es más corta que esto, se usa la de otra edición
SHORT_SYNOPSIS = 400
# Para reemplazar una sinopsis corta, solo cuenta el largo que MiniLM llega a leer
SYNOPSIS_SCORE_CAP = 1200

# "description" es una lista [encabezado, texto, texto, encabezado, ...] y solo algunas
# secciones describen el libro
SYNOPSIS_SECTIONS = {"From the Back Cover", "From the Inside Flap", "Product Description"}
OTHER_SECTIONS = {"About the Author", "Review", "Excerpt. © Reprinted by permission. All rights reserved."}

SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?])")
ALTERNATE_EDITION_RE = re.compile(r"--\s*This text refers to an? .*?edition\.?", re.IGNORECASE)
WHITESPACE_RE = re.compile(r"\s+")
STORE_AUTHOR_RE = re.compile(r"([^,()]+?)\s*\(Author\)")
PUBLISHER_DATE_RE = re.compile(r"\(([^()]*?(\d{4}))\)\s*$")  # "Little, Brown; 1st edition (May 8, 2012)"
YEAR_RE = re.compile(r"\b(\d{4})\b")
TITLE_SUFFIX_RE = re.compile(r"[:(\[].*$")  # subtítulo, "(Book 1)", "[Paperback]"
# "Deluxe Edition", "25th Anniversary Edition", "Movie Tie-In Edition" al final del título
EDITION_SUFFIX_RE = re.compile(
    r"\s*\b(?:(?:deluxe|special|collector'?s|collectors|limited|gift|illustrated|expanded|revised|"
    r"anniversary|classic|movie|tv|tie-in|media|new|reprint|reissue|large|print|mass|market|paperback|"
    r"hardcover|kindle|\d+(?:st|nd|rd|th))\s+)+edition\s*$"
)
OTHER_SUFFIX_RE = re.compile(r"\s+(?:complete\s*(?:&|and)\s*unabridged|unabridged|signature)\s*$")
# Ediciones de audio (ej. Project Hail Mary MP3-CD)
AUDIO_RE = re.compile(r"\b(?:with bonus cd|(?:low price\s+)?(?:audio\s+|mp3[- ]?)?cd|lib/e|audiobook)\b", re.IGNORECASE)
# Adaptaciones y obras derivadas
# Se busca en el título y el comienzo de la sinopsis, donde la edición se presenta
ADAPTATION_RE = re.compile(
    r"\b(?:graphic novel|comic(?:s| strip| book)?|manga|adapted|adaptation|abridged|retold|"
    r"study guide|summary (?:of|and analysis)|sparknotes|cliff'?s ?notes|workbook|coloring book)\b",
    re.IGNORECASE,
)
ADAPTATION_GENRES = {"Comics & Graphic Novels"}
TRAILING_ARTICLE_RE = re.compile(r"^(.*),\s*(the|a|an)$")  # "Trapped Girl, The" -> "The Trapped Girl"
NON_ALNUM_RE = re.compile(r"[^a-z0-9 ]")
HONORIFIC_RE = re.compile(r"^\s*(?:mr|mrs|ms|dr|prof)\.?\s+", re.IGNORECASE)


# --- Limpieza del marketing de las sinopsis ---
# Cita de una crítica con su atribución.
# Ejemplos: “Painfully beautiful.” —The New York Times Book Review."... recommended." - Novelspot
PULL_QUOTE_RE = re.compile(r"[“\"][^”\"]{1,600}[”\"](?:\s*[—–]+|\s+-{1,2})\s*")
# Palabras de una atribución
ATTRIBUTION_WORD_RE = re.compile(
    r"[A-Z0-9#][\w'’.&-]*,?|(?:of|the|and|&|for|on|in|at|de)\b,?|\([^()]{0,40}\)"
    r"|(?:reviewers?|reviews?|readers?|authors?|editors?|bloggers?|magazine|host|columnist|critic)\b[.,]?"
)
AUTHOR_OF_RE = re.compile(r"[^.“”\"]{0,60}?\bauthor of\s+", re.IGNORECASE)
# Frases que solo aparecen en el marketing, se buscan solo en el bloque inicial porque en
# medio de una trama pueden ser parte de la historia
MARKETING_RE = re.compile(
    r"#\s?1\b|new york times|usa today|wall street journal|national(?:ly)? best|international(?:ly)? best|"
    r"instant (?:#1 )?(?:national )?best|million copies|book club (?:pick|selection)|"
    r"now a (?:major )?(?:motion picture|movie|film|netflix|hbo|hulu|amazon|apple|tv|television|series)|"
    r"soon to be a|praise for|from the (?:#1 )?(?:new york times )?best-?selling author|"
    r"(?:award|prize)[- ]winning author|winner of the|finalist for|longlisted|shortlisted|"
    r"best books? of (?:the )?(?:year|decade)|editor'?s pick",
    re.IGNORECASE,
)
# Corta después de . ! ? salvo en iniciales y abreviaturas, y en los separadores que
# usa el marketing ("•")
SENTENCE_SPLIT_RE = re.compile(
    r"(?<=[.!?])(?<!\b[A-Z]\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bDr\.)(?<!\bSt\.)(?<!\bMrs\.)\s+(?=[A-Z“\"#(\d])"
    r"|(?<=!)(?=[A-Z])|\s*[•|*\n]\s*"
)
# Una oración de marketing más larga que esto siempre trae parte de la trama, se conserva
MAX_MARKETING_SENTENCE = 250
# Oraciones que hacen ruido en cualquier parte del texto (llamados a comprar, comparaciones con
# otros libros y avisos de reimpresiones)
NOISE_SENTENCE_RE = re.compile(
    r"scroll (?:up|to the top)|buy now|one[- ]click|(?:get|grab|order|download) your copy|add to cart|"
    r"\b(?:perfect|great|ideal) for (?:fans|readers) of|^for fans of|^fans of\b|if you (?:loved|liked|enjoyed)|"
    r"readers (?:of .{0,80})?will (?:love|enjoy)|is a reproduction of|may have (?:occasional )?imperfections|"
    r"culturally important|out of copyright|print on demand",
    re.IGNORECASE,
)


# --- Limpieza de formato ---
HTML_TAG_RE = re.compile(r"<[^>]{1,40}>")
URL_RE = re.compile(r"(?:https?://|www\.)\S+")
# Falta el espacio entre fragmentos
MISSING_SPACE_RE = re.compile(r"(?<=[a-z][.!?])(?=[A-Z][a-z])")
# La biografía del autor al final de la sinopsis
ABOUT_AUTHOR_RE = re.compile(r"\bAbout the Author\b", re.IGNORECASE)
# Ficha de algunos vendedores que aparece al final de la sinopsis
SELLER_HINT_RE = re.compile(r"pub date\s*:|\bpages\s*:\s*\d", re.IGNORECASE)
SELLER_FIELD_RE = re.compile(
    r"^(?:hard ?cover|paperback)\.\s*|\b(?:pub(?:lication)? date\s*:\s*[\d-]+|(?:number of )?pages\s*:\s*\d+"
    r"(?:\s*pages)?\.?|language\s*:\s*[A-Z][a-z]+|binding\s*:\s*[^.]*?\d+(?:\.\d+)?\s*x\s*\d+(?:\.\d+)?)\s*",
    re.IGNORECASE,
)
PUBLISHER_FIELD_RE = re.compile(r"\bpublisher\s*:\s*\.?\s*", re.IGNORECASE)


# Elimina citas de críticas con su atribución y deja un corte de oración en su lugar
def remove_pull_quotes(text: str) -> str:
    out, pos = [], 0
    for match in PULL_QUOTE_RE.finditer(text):
        if match.start() < pos:
            continue
        # La atribución es una seguidilla de palabras con mayúscula (ej. "The New York Times Book
        # Review"), si después sigue una minúscula, la última palabra ya es el comienzo de la
        # oración siguiente(ej. "—Kirkus Reviews Galip is a lawyer" -> se conserva "Galip is...")
        end, words = match.end(), []
        while True:
            while word := ATTRIBUTION_WORD_RE.match(text, end):
                words.append(word)
                end = word.end()
                while end < len(text) and text[end] == " ":
                    end += 1
            author_of = AUTHOR_OF_RE.match(text, end) if words and words[-1].group().endswith(",") else None
            if not author_of:
                break
            words.append(author_of)
            end = author_of.end()
        rest = text[end:end + 1]
        if not words or (len(words) == 1 and rest.islower()):
            # Diálogo dentro de la trama, no una crítica (ej. "Run!"—Harry shouted)
            continue
        if len(words) > 1 and rest.islower() and words[-1].group()[0].isupper():
            end = words[-1].start()
        out.append(text[pos:match.start()] + "\n")
        pos = end
    out.append(text[pos:])
    return "".join(out)


def is_shouting(sentence: str) -> bool:
    letters = [c for c in sentence if c.isalpha()]
    return len(letters) >= 8 and sum(c.isupper() for c in letters) / len(letters) >= 0.6


def remove_seller_fields(text: str) -> str:
    if not SELLER_HINT_RE.search(text):
        return text
    text = SELLER_FIELD_RE.sub("", text)
    out, pos = [], 0
    for match in PUBLISHER_FIELD_RE.finditer(text):
        # El nombre de la editorial son las palabras con mayúscula que siguen.
        # Si después viene una minúscula, la última ya es el comienzo de la sinopsis
        end, words = match.end(), []
        while len(words) < 4 and (word := ATTRIBUTION_WORD_RE.match(text, end)):
            words.append(word)
            end = word.end()
            while end < len(text) and text[end] == " ":
                end += 1
        if words and text[end:end + 1].islower():
            end = words[-1].start()
        out.append(text[pos:match.start()])
        pos = end
    out.append(text[pos:])
    return "".join(out)


def clean_format(text: str) -> str:
    text = html.unescape(text)
    text = URL_RE.sub("", HTML_TAG_RE.sub(" ", text))
    text = MISSING_SPACE_RE.sub(" ", text)
    text = remove_seller_fields(text)
    about = ABOUT_AUTHOR_RE.search(text)
    if about and about.start() > 0:
        text = text[:about.start()]
    return WHITESPACE_RE.sub(" ", text).strip()


# Saca el formato roto, el marketing y las oraciones que son ruido
def clean_synopsis(text: str, min_chars: int) -> str:
    text = clean_format(text)
    sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(remove_pull_quotes(text)) if s and s.strip()]
    kept, leading = [], True
    for sentence in sentences:
        short = len(sentence) <= MAX_MARKETING_SENTENCE
        if short and (is_shouting(sentence) or NOISE_SENTENCE_RE.search(sentence)
                      or (leading and MARKETING_RE.search(sentence))):
            continue
        leading = False
        kept.append(sentence)
    cleaned = " ".join(kept)
    # Si la limpieza deja poca información, mejor el texto (con formato arreglado) que perder el libro
    return cleaned if len(cleaned) >= min_chars else text


def join_fragments(parts) -> str:
    # Amazon corta el texto en cada itálica (ej. ["...author of the", "Lone Survivor", ", share..."])
    fragments = [p.strip() for p in parts if isinstance(p, str) and p.strip() and p.strip() != "Read more"]
    # En 6,5% de los libros cada viñeta viene duplicada ("Markers", "Markers", "Pens", "Pens").
    # Se saca la copia seguida, que solo gasta tokens y duplica su peso en el embedding
    fragments = [p for i, p in enumerate(fragments) if i == 0 or p != fragments[i - 1]]
    text = " ".join(fragments)
    text = ALTERNATE_EDITION_RE.sub("", text)
    text = SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)
    return WHITESPACE_RE.sub(" ", text).strip()


def synopsis(item: dict) -> str:
    # La sinopsis del editor está en "features" (91% de los libros), no en "description"
    if item.get("features"):
        return join_fragments(item["features"])
    keep, parts = False, []
    for part in item.get("description") or []:
        if not isinstance(part, str):
            continue
        if part.strip() in SYNOPSIS_SECTIONS | OTHER_SECTIONS:
            keep = part.strip() in SYNOPSIS_SECTIONS
        elif keep:
            parts.append(part)
    return join_fragments(parts)


def authors(item: dict) -> list[str]:
    # "author" trae solo el autor principal y falta en el 30% de los libros, "store" lista
    # a todos con su rol (autor, editor, etc.)
    names, seen = [], set()
    main = (item.get("author") or {}).get("name")
    candidates = [main.strip()] if isinstance(main, str) and main.strip() else []
    # A veces viene un prefijo pegado
    candidates += [re.split(r"\s{2,}", match.strip())[-1] for match in STORE_AUTHOR_RE.findall(item.get("store") or "")]
    for name in candidates:
        # Los dos campos escriben distinto al mismo autor (ej. "J.K. Rowling" / "J. K. Rowling")
        key = author_key(name)
        if name and key not in seen:
            seen.add(key)
            names.append(name)
    return names


def author_key(name: str) -> str:
    return NON_ALNUM_RE.sub("", HONORIFIC_RE.sub("", name).lower()).replace(" ", "")


# Devuelve (fecha como texto, año) si existe, sino (None, None)
def publish_date(details: dict):
    match = PUBLISHER_DATE_RE.search(details.get("Publisher") or "")
    if match:
        return match.group(1), int(match.group(2))
    date = details.get("Publication date")
    year = YEAR_RE.search(date) if isinstance(date, str) else None
    return (date, int(year.group(1))) if year else (None, None)


# Una clave (título, autor) por autor. Dos ediciones son el mismo 
# libro si comparten título y algún autor
def dedup_keys(title: str, author_names: list[str]) -> list[tuple[str, str]]:
    title = TITLE_SUFFIX_RE.sub("", AUDIO_RE.sub("", title.lower())).strip()
    title = TRAILING_ARTICLE_RE.sub(r"\2 \1", title)
    title = OTHER_SUFFIX_RE.sub("", EDITION_SUFFIX_RE.sub("", title))
    title = WHITESPACE_RE.sub(" ", NON_ALNUM_RE.sub("", title)).strip()
    # "J.K. Rowling" y "J. K. Rowling" -> "jkrowling"
    names = {author_key(name) for name in author_names}
    return [(title, name) for name in names] or [(title, "")]


# Edición de audio o adaptación. Solo importa al comparar ediciones de un mismo libro.
# Si todas son, por ejemplo, cómics, gana la más reseñada
def is_derived(title: str, description: str, categories: list[str]) -> bool:
    return bool(AUDIO_RE.search(title) or ADAPTATION_RE.search(f"{title} {description[:200]}")
                or ADAPTATION_GENRES & set(categories))


def build_book(item: dict, min_ratings: int, min_desc_chars: int):
    details = item.get("details") or {}
    if details.get("Language") != "English":
        return None
    rating_count = item.get("rating_number") or 0
    if rating_count < min_ratings:
        return None
    categories = [c for c in item.get("categories") or [] if isinstance(c, str)]
    # Sin categoría suelen ser productos mal cargados; el primer nivel siempre es "Books"
    if len(categories) < 2 or categories[1] in EXCLUDED_CATEGORIES:
        return None
    title = item.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    description = clean_synopsis(synopsis(item), min_desc_chars)
    if len(description) < min_desc_chars:
        return None

    date, year = publish_date(details)
    images = item.get("images") or []
    return {
        "id": item["parent_asin"],
        "title": title.strip(),
        "description": description,
        "authors": authors(item),
        # Dos niveles: "Science Fiction & Fantasy", "Fantasy" (el primero siempre es "Books")
        "genres": [g for g in dict.fromkeys(categories[1:]) if g not in GENERIC_GENRES],
        # Audio o adaptación: solo representa al libro si no hay otra edición
        "is_derived": is_derived(title, description, categories),
        "publish_date": date,
        "year": year,
        "isbn13": details.get("ISBN 13"),
        "rating": item.get("average_rating"),
        "rating_count": rating_count,
        "cover_url": images[0].get("large") if images and isinstance(images[0], dict) else None,
    }


def synopsis_score(book: dict) -> tuple[bool, int]:
    return not book["is_derived"], min(len(book["description"]), SYNOPSIS_SCORE_CAP)


def new_group(book: dict) -> dict:
    return {"book": book, "longest": book, "year": book["year"], "publish_date": book["publish_date"],
            "rating_count": book["rating_count"], "rating": book["rating"]}


# Combina una edición más en el grupo de su libro. Cada dato sale de la edición que mejor lo tiene
def add_edition(group: dict, book: dict) -> None:
    # Edición principal (título, tapa, autores, ISBN y sinopsis), se toma la original con más reseñas.
    # Amazon comparte las reseñas entre formatos, así que una adaptación a cómic puede tener
    # tantas como la novela, por eso primero se descartan audio y adaptaciones
    if (not book["is_derived"], book["rating_count"]) > (not group["book"]["is_derived"], group["book"]["rating_count"]):
        group["book"] = book
    # Sinopsis de reemplazo si la de la edición principal es corta -> la más larga de una original
    if synopsis_score(book) > synopsis_score(group["longest"]):
        group["longest"] = book
    # Año -> el más antiguo, lo más cercano a la primera publicación
    if book["year"] and (not group["year"] or book["year"] < group["year"]):
        group["year"], group["publish_date"] = book["year"], book["publish_date"]
    # Reseñas -> el máximo y no la suma, porque Amazon las comparte entre formatos
    if book["rating_count"] > group["rating_count"]:
        group["rating_count"], group["rating"] = book["rating_count"], book["rating"]


def finish_group(group: dict) -> dict:
    book = {key: value for key, value in group["book"].items() if key != "is_derived"}
    book.update({key: group[key] for key in ("year", "publish_date", "rating_count", "rating")})
    if len(book["description"]) < SHORT_SYNOPSIS and synopsis_score(group["longest"]) > synopsis_score(group["book"]):
        book["description"] = group["longest"]["description"]
    return book


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dump", help="ruta a meta_Books.jsonl.gz")
    parser.add_argument("output", help="ruta del JSONL de salida")
    parser.add_argument("--min-ratings", type=int, default=10,
                        help="descarta libros con menos reseñas que esto (default: 10)")
    parser.add_argument("--min-desc-chars", type=int, default=100,
                        help="descarta sinopsis más cortas que esto (default: 100)")
    args = parser.parse_args()

    start = time.time()
    total = errors = duplicates = 0
    groups = []  # un grupo por libro, con todas sus ediciones combinadas
    positions = {}  # clave (título, autor) -> posición en groups
    with gzip.open(args.dump, "rb") as dump:
        for line in dump:
            total += 1
            if total % 500_000 == 0:
                print(f"{total:,} líneas | {len(groups):,} libros | {time.time() - start:.0f}s", file=sys.stderr)

            # Filtro rápido antes de parsear, libros en ingles para miniLM
            if b'"Language": "English"' not in line:
                continue
            try:
                book = build_book(json.loads(line), args.min_ratings, args.min_desc_chars)
            except (ValueError, KeyError, TypeError, AttributeError):
                errors += 1
                continue
            if not book:
                continue
            keys = dedup_keys(book["title"], book["authors"])
            pos = next((positions[key] for key in keys if key in positions), None)
            if pos is None:
                pos = len(groups)
                groups.append(new_group(book))
            else:
                duplicates += 1
                add_edition(groups[pos], book)
            for key in keys:
                positions.setdefault(key, pos)

    with open(args.output, "w", encoding="utf-8") as out:
        for group in sorted(groups, key=lambda g: g["rating_count"], reverse=True):
            out.write(json.dumps(finish_group(group), ensure_ascii=False) + "\n")

    print(f"Listo: {total:,} líneas leídas, {len(groups):,} libros escritos, {duplicates:,} ediciones "
          f"repetidas unidas, {errors:,} líneas con error, {time.time() - start:.0f}s", file=sys.stderr)


if __name__ == "__main__":
    main()
