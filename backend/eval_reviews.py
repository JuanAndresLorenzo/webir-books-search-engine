"""Evalúa la búsqueda semántica usando reseñas de Amazon como consultas (known-item search).

La idea: una reseña describe un libro con las palabras de un lector, no con las de la sinopsis
indexada. Se usa la reseña como consulta y se mide en qué posición aparece el libro reseñado.
Las reseñas no están en Qdrant, solo se embeben en el momento como cualquier consulta.

Tiene dos pasos, para que todas las variantes que se comparen usen el mismo conjunto de consultas:

1. build: elige libros al azar de la colección, busca una reseña de cada uno en el dump de
   reseñas de Books (Amazon Reviews 2023, Books.jsonl.gz, se lee comprimido y en streaming)
   y escribe las consultas. En la reseña se tapan el título y los autores, para que el acierto
   venga de la semántica y no de que el nombre aparezca en el texto.

       python backend/eval_reviews.py build Books.jsonl.gz eval_queries.jsonl --n 1000

2. bm25-index (opcional): arma un índice BM25 (búsqueda por palabras clave) con el mismo texto
   que se embebió de cada libro, leído de Qdrant, para comparar contra la búsqueda semántica.
   Se arma una sola vez y queda en disco. Necesita `pip install bm25s PyStemmer`.

       python backend/eval_reviews.py bm25-index bm25_index

3. paraphrase (opcional): para los mismos libros de las consultas, le pide a un LLM una consulta
   vaga escrita a partir de la sinopsis, como la que haría alguien que se acuerda a medias de qué
   trataba el libro: sin nombres propios y con palabras distintas a las de la sinopsis.
   Por defecto usa un modelo local con Ollama (gratis; con una GPU de 8 GB tarda del orden de
   media hora para 1000 consultas). Si se corta, al volver a correrlo sigue desde donde quedó.

       ollama pull qwen2.5:7b
       python backend/eval_reviews.py paraphrase eval_queries.jsonl eval_queries_vague.jsonl

   Con --provider claude usa la Message Batches API de Anthropic en su lugar (pago; necesita
   `pip install anthropic` y credenciales). Si se corta, se retoma con --batch-id.

4. run: corre cada consulta, busca y calcula Recall@k, MRR y nDCG.
   Sin --bm25-index evalúa solo la búsqueda semántica (MiniLM + Qdrant). Con --bm25-index
   evalúa además BM25 y el híbrido (los dos rankings combinados con Reciprocal Rank Fusion).

       python backend/eval_reviews.py run eval_queries.jsonl
       python backend/eval_reviews.py run eval_queries.jsonl --bm25-index bm25_index --out eval_results.jsonl

   Acepta varios archivos de consultas y muestra las tablas de cada uno:

       python backend/eval_reviews.py run eval_queries.jsonl eval_queries_vague.jsonl --bm25-index bm25_index

   --out guarda el detalle por consulta (posición, primeros resultados) para mirar los fallos.

Con el stack levantado (o al menos `docker compose up -d qdrant`) y la colección ya indexada.
Variables de entorno: QDRANT_HOST (default localhost), QDRANT_PORT (default 6333), MODEL_NAME.
"""
import argparse
import gzip
import html
import json
import math
import os
import random
import re
import sys
import time
import uuid

from qdrant_client import QdrantClient
from qdrant_client.models import QueryRequest, Sample, SampleQuery

from index_books import COLLECTION_NAME, MAX_EMBED_CHARS, MODEL_NAME, embedding_text

# Se sortean más libros que consultas pedidas porque muchos no tienen ninguna reseña que sirva
OVERSAMPLE = 4
# Las reseñas cortas ("Great book, loved it!") no describen nada y no se pueden encontrar
DEFAULT_MIN_CHARS = 300
RECALL_KS = (1, 5, 10, 50, 100)
# Constante estándar de Reciprocal Rank Fusion: el puntaje de un libro es la suma de
# 1 / (RRF_K + posición) en cada ranking
RRF_K = 60
METHODS = ("dense", "bm25", "hybrid")
METHOD_NAMES = {"dense": "MiniLM", "bm25": "BM25", "hybrid": "Híbrido"}
SCROLL_BATCH = 2000

# Modelo local por defecto: entra en 8 GB de VRAM y alcanza para reescribir una sinopsis
OLLAMA_MODEL = "qwen2.5:7b"
OLLAMA_URL = "http://localhost:11434"
CLAUDE_MODEL = "claude-opus-5-5"
PARAPHRASE_SYSTEM = """You write search queries for evaluating a book search engine.

Given a book's title, genres and synopsis, write the query a reader would type into a book search box \
when they half-remember what the book was about but not its name.

Rules:
- One or two sentences, 10 to 30 words, in English.
- No proper nouns at all: no title, author, character, place, organization, series or brand names.
- Describe the premise, themes, setting type and mood in general terms. Prefer everyday words and \
synonyms over the distinctive vocabulary of the synopsis: if the synopsis says "necromancer", \
say something like "someone who raises the dead".
- Keep it vague the way real memory is vague: leave out minor plot details.
- Output only the query, with no quotes, labels or explanation."""
BATCH_POLL_SECONDS = 30
# Rangos de cantidad de reseñas, para ver si funciona distinto con libros populares y desconocidos
POPULARITY_BUCKETS = ((0, 50, "< 50 reseñas"), (50, 500, "50-500 reseñas"), (500, math.inf, "> 500 reseñas"))

# Rangos de "solapamiento": qué parte de las palabras de la consulta aparece tal cual en el texto
# indexado del libro. Cuanto más bajo, más vaga es la consulta respecto del libro, y menos le
# sirve a BM25 (que solo cuenta palabras exactas)
OVERLAP_BUCKETS = ((0, 0.4, "solapamiento < 40%"), (0.4, 0.7, "solapamiento 40-70%"), (0.7, 1.01, "solapamiento > 70%"))
WORD_RE = re.compile(r"[a-z]{3,}")
OVERLAP_STOPWORDS = set(
    "the and for with from that this was were are his her their they them its into about after before "
    "who what when where which while has have had not but you your our one two all can will would "
    "book books novel story stories".split()
)

# Se chequea el ASIN con una regex antes de parsear el JSON: el dump tiene decenas de millones
# de reseñas y casi todas son de libros que no se sortearon
PARENT_ASIN_RE = re.compile(rb'"parent_asin":\s*"([^"]+)"')
BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")
TITLE_SUFFIX_RE = re.compile(r"\s*[:(\[].*$")  # subtítulo, "(Book 1)", "[Paperback]"
# Nombres o títulos más cortos que esto no se tapan: "It" o "Us" aparecen en cualquier reseña
MIN_MASK_CHARS = 4


def client() -> QdrantClient:
    return QdrantClient(
        host=os.getenv("QDRANT_HOST", "localhost"),
        port=int(os.getenv("QDRANT_PORT", 6333)),
        timeout=120,
    )


def point_id(asin: str) -> str:
    # El mismo id que usa index_books.py
    return str(uuid.uuid5(uuid.NAMESPACE_URL, asin))


def clean_review(text: str) -> str:
    text = TAG_RE.sub(" ", BR_RE.sub(" ", html.unescape(text)))
    return WHITESPACE_RE.sub(" ", text).strip()


def mask_pattern(title: str, authors: list[str]) -> re.Pattern | None:
    # Título completo, título sin subtítulo, nombre completo y apellido de cada autor
    names = {title, TITLE_SUFFIX_RE.sub("", title)}
    for author in authors:
        names.add(author)
        names.add(author.split()[-1] if author.split() else "")
    names = sorted((n.strip() for n in names if len(n.strip()) >= MIN_MASK_CHARS), key=len, reverse=True)
    if not names:
        return None
    # Los más largos primero, así "The Name of the Wind" se tapa entero antes que "Wind".
    # Se usan lookarounds en vez de \b porque \b no corta después de un título que termina
    # en puntuación, como "... (Illustrated)"
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(n) for n in names) + r")(?!\w)", re.IGNORECASE)


def sample_books(n: int) -> dict[str, dict]:
    result = client().query_points(
        COLLECTION_NAME,
        query=SampleQuery(sample=Sample.RANDOM),
        limit=n,
        with_payload=["asin", "title", "authors", "rating_count"],
    )
    return {p.payload["asin"]: p.payload for p in result.points if p.payload.get("asin")}


def build(args):
    print(f"Sorteando {args.n * OVERSAMPLE:,} libros de la colección '{COLLECTION_NAME}'...")
    books = sample_books(args.n * OVERSAMPLE)
    if not books:
        sys.exit("La colección está vacía o los puntos no tienen 'asin' (¿se indexó con index_books.py?)")

    # Por libro se queda con la reseña más votada como útil (y la más larga si empatan)
    best: dict[str, tuple] = {}
    start = time.time()
    with gzip.open(args.reviews, "rb") as f:
        for i, line in enumerate(f, 1):
            if i % 1_000_000 == 0:
                print(f"{i:,} reseñas leídas | {len(best):,} libros con reseña | "
                      f"{i / (time.time() - start):,.0f} reseñas/s", flush=True)
            match = PARENT_ASIN_RE.search(line)
            if not match or (asin := match.group(1).decode()) not in books:
                continue
            review = json.loads(line)
            text = clean_review(review.get("text") or "")
            if len(text) < args.min_chars:
                continue
            key = (review.get("helpful_vote") or 0, len(text))
            if asin not in best or key > best[asin][0]:
                best[asin] = (key, text)

    print(f"{len(best):,} de {len(books):,} libros sorteados tienen una reseña de al menos {args.min_chars} caracteres")
    asins = sorted(best)
    random.Random(args.seed).shuffle(asins)
    asins = asins[:args.n]
    if len(asins) < args.n:
        print(f"Aviso: solo se armaron {len(asins):,} consultas de las {args.n:,} pedidas")

    with open(args.output, "w", encoding="utf-8") as out:
        for asin in asins:
            book = books[asin]
            text = best[asin][1]
            pattern = mask_pattern(book["title"], book.get("authors") or [])
            query = pattern.sub("___", text) if pattern else text
            out.write(json.dumps({
                "asin": asin,
                "title": book["title"],
                "authors": book.get("authors") or [],
                "rating_count": book.get("rating_count") or 0,
                "query": query,
            }, ensure_ascii=False) + "\n")
    print(f"Listo: {len(asins):,} consultas en {args.output}")


def book_prompts(queries: list[dict]) -> dict[str, str]:
    # Por libro (ASIN), el pedido al modelo con título, géneros y sinopsis sacados de Qdrant
    qdrant = client()
    ids = [point_id(q["asin"]) for q in queries]
    points = []
    for i in range(0, len(ids), 500):
        points += qdrant.retrieve(COLLECTION_NAME, ids=ids[i:i + 500], with_payload=["asin", "title", "genres", "text"])
    prompts = {}
    for p in points:
        genres = ", ".join(p.payload.get("genres") or []) or "unknown"
        prompts[p.payload["asin"]] = (f"Title: {p.payload.get('title', '')}\nGenres: {genres}\n"
                                      f"Synopsis: {p.payload.get('text', '')}")
    missing = sum(q["asin"] not in prompts for q in queries)
    if missing:
        print(f"Aviso: {missing:,} libros de las consultas no están en la colección y se saltean")
    return prompts


def clean_generated(text: str) -> str:
    return text.strip().strip('"').strip()


def vague_query_record(q: dict, text: str) -> str:
    # Por las dudas, se tapan título y autores si el modelo los nombró igual
    pattern = mask_pattern(q["title"], q.get("authors") or [])
    return json.dumps({**q, "query": pattern.sub("___", text) if pattern else text}, ensure_ascii=False) + "\n"


def paraphrase_ollama(queries: list[dict], args):
    import httpx
    from concurrent.futures import ThreadPoolExecutor

    # Se escribe cada consulta apenas se genera: si se corta, al volver a correrlo se saltean
    # los libros que ya están en el archivo de salida
    done = set()
    if os.path.exists(args.output):
        with open(args.output, encoding="utf-8") as f:
            done = {json.loads(line)["asin"] for line in f if line.strip()}
        if done:
            print(f"Retomando: {len(done):,} consultas ya generadas en {args.output}")
    pending = [q for q in queries if q["asin"] not in done]
    prompts = book_prompts(pending)
    pending = [q for q in pending if q["asin"] in prompts]

    http = httpx.Client(base_url=args.ollama_url, timeout=300)

    def generate(q: dict) -> tuple[dict, str | None]:
        response = http.post("/api/chat", json={
            "model": args.model,
            "messages": [{"role": "system", "content": PARAPHRASE_SYSTEM},
                         {"role": "user", "content": prompts[q["asin"]]}],
            "stream": False,
            # Tope de largo por si el modelo se va por las ramas (la consulta pedida son ~30 palabras)
            "options": {"temperature": 0.7, "num_predict": 200},
        })
        response.raise_for_status()
        return q, clean_generated(response.json()["message"]["content"]) or None

    try:
        has_model = http.post("/api/show", json={"model": args.model}).status_code == 200
    except httpx.HTTPError:
        sys.exit(f"No se pudo conectar con Ollama en {args.ollama_url}. ¿Está corriendo (`ollama serve`)?")
    if not has_model:
        sys.exit(f"Ollama no tiene el modelo '{args.model}'. Bajalo con: ollama pull {args.model}")

    print(f"Generando {len(pending):,} consultas con {args.model} (Ollama)...")
    start, written, failed = time.time(), 0, 0
    with open(args.output, "a", encoding="utf-8") as out, ThreadPoolExecutor(args.workers) as pool:
        for q, text in pool.map(generate, pending):
            if not text:
                failed += 1
                continue
            out.write(vague_query_record(q, text))
            out.flush()
            written += 1
            if written % 25 == 0:
                rate = written / (time.time() - start)
                print(f"{written:,} / {len(pending):,} | {rate:.1f} consultas/s | "
                      f"faltan ~{(len(pending) - written) / rate / 60:.0f} min", flush=True)
    if failed:
        print(f"Aviso: {failed:,} respuestas vacías")
    print(f"Listo: {len(done) + written:,} consultas vagas en {args.output}")


def paraphrase_claude(queries: list[dict], args):
    import anthropic
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    claude = anthropic.Anthropic()
    if args.batch_id:
        batch_id = args.batch_id
        print(f"Retomando el batch {batch_id}...")
    else:
        requests = [
            Request(
                # custom_id solo admite letras, números, "_" y "-", y el ASIN ya cumple
                custom_id=asin,
                params=MessageCreateParamsNonStreaming(
                    model=args.model,
                    max_tokens=4000,
                    # Reescribir una sinopsis es una tarea simple, no necesita pensar mucho
                    output_config={"effort": "low"},
                    system=PARAPHRASE_SYSTEM,
                    messages=[{"role": "user", "content": prompt}],
                ),
            )
            for asin, prompt in book_prompts(queries).items()
        ]
        batch_id = claude.messages.batches.create(requests=requests).id
        print(f"Batch {batch_id} creado con {len(requests):,} pedidos a {args.model}.")
        print(f"Si se corta, retomalo con --batch-id {batch_id}")

    while True:
        batch = claude.messages.batches.retrieve(batch_id)
        counts = batch.request_counts
        print(f"Estado: {batch.processing_status} | en proceso {counts.processing:,} | "
              f"listos {counts.succeeded:,} | con error {counts.errored:,}", flush=True)
        if batch.processing_status == "ended":
            break
        time.sleep(BATCH_POLL_SECONDS)

    # Los resultados llegan en cualquier orden: se indexan por custom_id (el ASIN)
    vague, failed = {}, {}
    for result in claude.messages.batches.results(batch_id):
        if result.result.type != "succeeded":
            failed[result.custom_id] = result.result.type
            continue
        message = result.result.message
        text = clean_generated(next((b.text for b in message.content if b.type == "text"), ""))
        if message.stop_reason != "end_turn" or not text:
            failed[result.custom_id] = message.stop_reason
            continue
        vague[result.custom_id] = text

    with open(args.output, "w", encoding="utf-8") as out:
        for q in queries:
            if q["asin"] in vague:
                out.write(vague_query_record(q, vague[q["asin"]]))
    if failed:
        print(f"Aviso: {len(failed):,} pedidos fallaron o no terminaron bien: "
              + ", ".join(f"{k}={v}" for k, v in list(failed.items())[:5]))
    print(f"Listo: {len(vague):,} consultas vagas en {args.output}")


def paraphrase(args):
    with open(args.queries, encoding="utf-8") as f:
        queries = [json.loads(line) for line in f if line.strip()]
    if args.model is None:
        args.model = OLLAMA_MODEL if args.provider == "ollama" else CLAUDE_MODEL
    if args.provider == "ollama":
        paraphrase_ollama(queries, args)
    else:
        paraphrase_claude(queries, args)


def content_words(text: str, stem) -> set[str]:
    return {stem(w) for w in WORD_RE.findall(text.lower()) if w not in OVERLAP_STOPWORDS}


def word_overlap(queries: list[dict]) -> list[float | None]:
    # Se compara contra el mismo texto que se indexó de cada libro (título + géneros + sinopsis).
    # Con stemming, así "wolves" y "wolf" cuentan como la misma palabra
    try:
        stem = make_stemmer()
    except ImportError:
        stem = lambda w: w
    qdrant = client()
    ids = [point_id(q["asin"]) for q in queries]
    points = []
    for i in range(0, len(ids), 500):
        points += qdrant.retrieve(COLLECTION_NAME, ids=ids[i:i + 500], with_payload=["asin", "title", "genres", "text"])
    books = {p.payload["asin"]: content_words(embedding_text({
        "title": p.payload.get("title") or "", "genres": p.payload.get("genres"),
        "description": p.payload.get("text") or ""}), stem) for p in points}
    result = []
    for q in queries:
        words = content_words(q["query"], stem)
        result.append(len(words & books[q["asin"]]) / len(words) if words and q["asin"] in books else None)
    return result


def metrics(ranks: list[int | None], k_max: int) -> dict[str, float]:
    # Un solo libro relevante por consulta: nDCG = 1 / log2(posición + 1), MRR = 1 / posición
    n = len(ranks)
    found = sorted(r for r in ranks if r is not None)
    result = {f"Recall@{k}": sum(r <= k for r in found) / n for k in RECALL_KS if k <= k_max}
    result[f"MRR@{k_max}"] = sum(1 / r for r in found) / n
    result["nDCG@10"] = sum(1 / math.log2(r + 1) for r in found if r <= 10) / n
    result["mediana posición (encontrados)"] = found[len(found) // 2] if found else None
    return result


def print_table(title: str, ranks_by_method: dict[str, list[int | None]], k_max: int):
    n = len(next(iter(ranks_by_method.values())))
    print(f"\n{title} ({n:,} consultas)")
    columns = {m: metrics(r, k_max) for m, r in ranks_by_method.items()}
    print(f"  {'':<32}" + "".join(f"{METHOD_NAMES[m]:>10}" for m in columns))
    for name in next(iter(columns.values())):
        cells = [values[name] for values in columns.values()]
        print(f"  {name:<32}" + "".join(f"{c:>10.3f}" if isinstance(c, float) else f"{'-' if c is None else c:>10}"
                                        for c in cells))


def make_stemmer():
    import Stemmer
    return Stemmer.Stemmer("english").stemWord


def bm25_index(args):
    import bm25s
    from bm25s.tokenization import Tokenizer

    # Mismo texto que se embebió (título + géneros + sinopsis, recortado igual), así los dos
    # métodos compiten con la misma información de cada libro
    tokenizer = Tokenizer(stopwords="en", stemmer=make_stemmer())
    token_ids, asins, titles = [], [], []
    qdrant = client()
    offset = None
    start = time.time()
    print(f"Leyendo los libros de '{COLLECTION_NAME}'...")
    while True:
        points, offset = qdrant.scroll(COLLECTION_NAME, limit=SCROLL_BATCH, offset=offset,
                                       with_payload=["asin", "title", "genres", "text"], with_vectors=False)
        books = [{"title": p.payload.get("title") or "", "genres": p.payload.get("genres"),
                  "description": p.payload.get("text") or ""} for p in points]
        token_ids += tokenizer.tokenize([embedding_text(b) for b in books], update_vocab=True,
                                        return_as="ids", show_progress=False)
        asins += [p.payload.get("asin") for p in points]
        titles += [b["title"] for b in books]
        if len(asins) % 100_000 < SCROLL_BATCH:
            print(f"{len(asins):,} libros tokenizados | {len(asins) / (time.time() - start):,.0f} libros/s", flush=True)
        if offset is None:
            break

    print(f"Armando el índice BM25 de {len(asins):,} libros...")
    retriever = bm25s.BM25()
    retriever.index(bm25s.tokenization.Tokenized(ids=token_ids, vocab=tokenizer.get_vocab_dict()))
    retriever.save(args.output)
    tokenizer.save_vocab(args.output)
    tokenizer.save_stopwords(args.output)
    with open(os.path.join(args.output, "books.json"), "w", encoding="utf-8") as f:
        json.dump({"asins": asins, "titles": titles}, f, ensure_ascii=False)
    print(f"Listo: índice en {args.output}/ ({time.time() - start:,.0f} s)")


# El modelo y el índice BM25 se cargan una sola vez aunque se evalúen varios archivos de consultas
_loaded = {}


# Cada búsqueda devuelve, por consulta, la lista ordenada de (id del punto en Qdrant, título)

def dense_search(texts: list[str], args) -> list[list[tuple[str, str]]]:
    from fastembed import TextEmbedding

    if "model" not in _loaded:
        print(f"Cargando modelo {MODEL_NAME}...")
        _loaded["model"] = TextEmbedding(MODEL_NAME)
    model = _loaded["model"]
    print(f"MiniLM: embebiendo {len(texts):,} consultas y buscando en '{COLLECTION_NAME}'...")
    vectors = list(model.embed(texts, batch_size=64))
    qdrant = client()
    responses = []
    for i in range(0, len(vectors), args.batch_size):
        requests = [QueryRequest(query=v.tolist(), limit=args.k, with_payload=["title"])
                    for v in vectors[i:i + args.batch_size]]
        responses += qdrant.query_batch_points(COLLECTION_NAME, requests=requests)
    return [[(str(p.id), p.payload.get("title")) for p in r.points] for r in responses]


def bm25_search(texts: list[str], args) -> list[list[tuple[str, str]]]:
    import bm25s
    from bm25s.tokenization import Tokenizer

    if "bm25" not in _loaded:
        print(f"BM25: cargando el índice de {args.bm25_index}/...")
        tokenizer = Tokenizer(stopwords="en", stemmer=make_stemmer())
        tokenizer.load_vocab(args.bm25_index)
        tokenizer.load_stopwords(args.bm25_index)
        with open(os.path.join(args.bm25_index, "books.json"), encoding="utf-8") as f:
            books = json.load(f)
        _loaded["bm25"] = (bm25s.BM25.load(args.bm25_index), tokenizer, books)
    retriever, tokenizer, books = _loaded["bm25"]
    print(f"BM25: buscando {len(texts):,} consultas...")
    # update_vocab=False: las palabras de la consulta que no están en ningún libro se descartan
    query_tokens = tokenizer.tokenize(texts, update_vocab=False, return_as="tuple", show_progress=False)
    docs, scores = retriever.retrieve(query_tokens, k=args.k, n_threads=-1, show_progress=False)
    return [[(point_id(books["asins"][d]), books["titles"][d]) for d, s in zip(row, row_scores) if s > 0]
            for row, row_scores in zip(docs.tolist(), scores.tolist())]


def rrf(*rankings: list[tuple[str, str]], k_max: int) -> list[tuple[str, str]]:
    scores, titles = {}, {}
    for ranking in rankings:
        for position, (pid, title) in enumerate(ranking, 1):
            scores[pid] = scores.get(pid, 0) + 1 / (RRF_K + position)
            titles[pid] = title
    best = sorted(scores, key=scores.get, reverse=True)[:k_max]
    return [(pid, titles[pid]) for pid in best]


def run(args):
    if args.bm25_index and not os.path.exists(os.path.join(args.bm25_index, "params.index.json")):
        sys.exit(f"No hay un índice BM25 en {args.bm25_index}/. Armalo primero con:\n"
                 f"    python backend/eval_reviews.py bm25-index {args.bm25_index}")
    query_sets = {}
    for path in args.queries:
        with open(path, encoding="utf-8") as f:
            query_sets[path] = [json.loads(line) for line in f if line.strip()]
        if not query_sets[path]:
            sys.exit(f"{path} no tiene consultas")

    details = []
    for path, queries in query_sets.items():
        print(f"\n========== {path} ==========")
        details += evaluate(path, queries, args)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as out:
            for d in details:
                out.write(json.dumps(d, ensure_ascii=False) + "\n")
        print(f"\nDetalle por consulta en {args.out}")


def evaluate(path: str, queries: list[dict], args) -> list[dict]:
    methods = ["dense", "bm25", "hybrid"] if args.bm25_index else ["dense"]

    # Mismo recorte para todos los métodos, así comparan con la misma consulta
    # (MiniLM lee ~256 tokens igual)
    texts = [q["query"][:args.max_chars] for q in queries]
    results = {"dense": dense_search(texts, args)}
    if args.bm25_index:
        results["bm25"] = bm25_search(texts, args)
        results["hybrid"] = [rrf(d, b, k_max=args.k) for d, b in zip(results["dense"], results["bm25"])]

    overlaps = word_overlap(queries)
    ranks = {m: [] for m in methods}
    details = []
    for i, q in enumerate(queries):
        target = point_id(q["asin"])
        detail = {"queries_file": path, "asin": q["asin"], "title": q["title"], "query": q["query"][:300],
                  "overlap": round(overlaps[i], 3) if overlaps[i] is not None else None}
        for m in methods:
            ids = [pid for pid, _ in results[m][i]]
            rank = ids.index(target) + 1 if target in ids else None
            ranks[m].append(rank)
            detail[f"rank_{m}"] = rank
        for m in methods:
            detail[f"top_5_{m}"] = [title for _, title in results[m][i][:5]]
        details.append(detail)

    print_table("Total", ranks, args.k)
    for low, high, label in POPULARITY_BUCKETS:
        selected = [i for i, q in enumerate(queries) if low <= q.get("rating_count", 0) < high]
        if selected:
            print_table(label, {m: [r[i] for i in selected] for m, r in ranks.items()}, args.k)
    valid = [o for o in overlaps if o is not None]
    if valid:
        print(f"\nSolapamiento promedio de palabras con el libro: {sum(valid) / len(valid):.0%}")
    for low, high, label in OVERLAP_BUCKETS:
        selected = [i for i, o in enumerate(overlaps) if o is not None and low <= o < high]
        if selected:
            print_table(label, {m: [r[i] for i in selected] for m, r in ranks.items()}, args.k)
    return details


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="arma el conjunto de consultas a partir de las reseñas")
    p_build.add_argument("reviews", help="ruta a Books.jsonl.gz (reseñas de Amazon Reviews 2023)")
    p_build.add_argument("output", help="JSONL de salida con las consultas")
    p_build.add_argument("--n", type=int, default=1000, help="cantidad de consultas (default 1000)")
    p_build.add_argument("--min-chars", type=int, default=DEFAULT_MIN_CHARS,
                         help=f"largo mínimo de la reseña (default {DEFAULT_MIN_CHARS})")
    p_build.add_argument("--seed", type=int, default=42, help="semilla para elegir entre los libros con reseña")
    p_build.set_defaults(func=build)

    p_bm25 = sub.add_parser("bm25-index", help="arma el índice BM25 con los libros de la colección")
    p_bm25.add_argument("output", help="carpeta donde se guarda el índice")
    p_bm25.set_defaults(func=bm25_index)

    p_para = sub.add_parser("paraphrase", help="arma consultas vagas a partir de las sinopsis, con un LLM")
    p_para.add_argument("queries", help="JSONL generado por build (se usan los mismos libros)")
    p_para.add_argument("output", help="JSONL de salida con las consultas vagas")
    p_para.add_argument("--provider", choices=("ollama", "claude"), default="ollama",
                        help="ollama (local, default) o claude (API de Anthropic, pago)")
    p_para.add_argument("--model", help=f"modelo a usar (default {OLLAMA_MODEL} con ollama, {CLAUDE_MODEL} con claude)")
    p_para.add_argument("--ollama-url", default=OLLAMA_URL, help=f"URL de Ollama (default {OLLAMA_URL})")
    p_para.add_argument("--workers", type=int, default=4, help="pedidos en paralelo a Ollama (default 4)")
    p_para.add_argument("--batch-id", help="con claude: retoma un batch ya creado en vez de crear uno nuevo")
    p_para.set_defaults(func=paraphrase)

    p_run = sub.add_parser("run", help="corre las consultas y calcula las métricas")
    p_run.add_argument("queries", nargs="+", help="uno o más JSONL de consultas (de build o paraphrase)")
    p_run.add_argument("--k", type=int, default=100, help="cuántos resultados pedir por consulta (default 100)")
    p_run.add_argument("--max-chars", type=int, default=MAX_EMBED_CHARS,
                       help=f"recorte de la consulta antes de embeber (default {MAX_EMBED_CHARS})")
    p_run.add_argument("--batch-size", type=int, default=64, help="consultas por request a Qdrant")
    p_run.add_argument("--bm25-index", help="carpeta del índice BM25: agrega BM25 y el híbrido a la comparación")
    p_run.add_argument("--out", help="JSONL con el detalle por consulta")
    p_run.set_defaults(func=run)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
