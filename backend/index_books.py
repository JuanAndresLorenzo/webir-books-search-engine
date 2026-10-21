"""Indexa en Qdrant los libros de amazon.jsonl (generado por parse_amazon.py).

Genera los embeddings en batch con el mismo modelo que usa la API y hace
upserts por lotes directo a Qdrant, sin pasar por el endpoint /index.

Uso (con Qdrant levantado, p. ej. `docker compose up -d qdrant`):
    python backend/index_books.py amazon.jsonl
    python backend/index_books.py amazon.jsonl --limit 10000     # prueba rápida (los 10.000 con más reseñas)
    python backend/index_books.py amazon.jsonl --skip 500000     # retomar una corrida cortada
    python backend/index_books.py amazon.jsonl --recreate        # borra la colección y empieza de cero
    python backend/index_books.py amazon.jsonl --gpu             # embebe con CUDA (~3x más rápido en una MX450)

También acepta el books.jsonl de parse_dump.py (Open Library).

Con --gpu el batch por defecto baja a 32: en una MX450 (2 GB) rinde 124 libros/s, contra 113 con 64,
32 con 128 y 10 con 256, porque los batches grandes desbordan la VRAM.

Para --gpu hay que reemplazar onnxruntime por su versión con CUDA (en un venv aparte del de la API):
    pip uninstall -y onnxruntime
    pip install "onnxruntime-gpu[cuda,cudnn]" fastembed-gpu

Variables de entorno: QDRANT_HOST (default localhost), QDRANT_PORT (default 6333), MODEL_NAME.
"""
import argparse
import itertools
import json
import os
import sys
import time
import uuid

from fastembed import TextEmbedding
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, OptimizersConfigDiff, PointStruct, VectorParams

# Mismos valores que main.py, para que la API busque sobre lo que se indexa acá
COLLECTION_NAME = "documentos_minilm"
MODEL_NAME = os.getenv("MODEL_NAME", "sentence-transformers/all-MiniLM-L6-v2")
VECTOR_SIZE = 384
DEFAULT_INDEXING_THRESHOLD = 10_000  # KB, default de Qdrant
# Recorte del texto a embeber, evita tokenizar texto que se descarta. El límite real de MiniLM es de 256 tokens 
# (aprox. 1200 caracteres).
# El 30% de las sinopsis supera los 256 tokens igual y pierde el final, el 5% supera 512.
MAX_EMBED_CHARS = 1000
CHUNK_SIZE = 5000  # libros que se leen y ordenan por largo antes de embeber


def read_books(path: str, skip: int, limit: int | None):
    with open(path, encoding="utf-8") as f:
        lines = itertools.islice(f, skip, skip + limit if limit else None)
        for line in lines:
            yield json.loads(line)


def embedding_text(book: dict) -> str:
    # El género va antes de la sinopsis para que consultas como "a fantasy book about..."
    # lo tengan en cuenta.
    genres = f"Genre: {', '.join(book['genres'])}. " if book.get("genres") else ""
    return f"{book['title']}. {genres}{book['description']}"[:MAX_EMBED_CHARS]


def to_point(book: dict, vector) -> PointStruct:
    # Se guardan todos los campos del libro, "text" y "title" son los que muestra el frontend
    payload = {key: value for key, value in book.items() if key not in ("id", "description")}
    return PointStruct(
        # Qdrant solo acepta ids enteros o UUID, y como muchos de los ASIN 
        # no son numéricos se usa un UUID derivado del ASIN
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, book["id"])),
        vector=vector.tolist(),
        payload={**payload, "text": book["description"], "asin": book["id"]},
    )


def prepare_collection(client: QdrantClient, recreate: bool):
    if recreate and client.collection_exists(COLLECTION_NAME):
        print(f"Borrando colección '{COLLECTION_NAME}'...")
        client.delete_collection(COLLECTION_NAME)
    if not client.collection_exists(COLLECTION_NAME):
        print(f"Creando colección '{COLLECTION_NAME}'...")
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
        )


def batched(iterable, size: int):
    # Equivalente a itertools.batched, que recién existe desde Python 3.12
    iterator = iter(iterable)
    while batch := list(itertools.islice(iterator, size)):
        yield batch


def count_lines(path: str) -> int:
    with open(path, "rb") as f:
        return sum(1 for _ in f)


def format_eta(seconds: float) -> str:
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours}h{rest // 60:02d}m"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("books", help="ruta a books.jsonl")
    parser.add_argument("--skip", type=int, default=0, help="saltea los primeros N libros (para retomar)")
    parser.add_argument("--limit", type=int, default=None, help="indexa como máximo N libros")
    parser.add_argument("--batch-size", type=int, default=None,
                        help="libros por batch de embedding/upsert (default 64, o 32 con --gpu)")
    parser.add_argument("--recreate", action="store_true", help="borra la colección antes de indexar")
    parser.add_argument("--gpu", action="store_true", help="genera los embeddings con CUDA (requiere onnxruntime-gpu)")
    args = parser.parse_args()
    if args.batch_size is None:
        args.batch_size = 32 if args.gpu else 64

    if args.gpu:
        import onnxruntime
        # Carga las DLLs de CUDA/cuDNN instaladas por pip; si falta alguna, ONNX Runtime
        # vuelve a la CPU sin avisar, así que se corta antes de empezar
        onnxruntime.preload_dlls()
        if "CUDAExecutionProvider" not in onnxruntime.get_available_providers():
            sys.exit("CUDA no está disponible: instalá onnxruntime-gpu (ver la ayuda del script)")

    total = count_lines(args.books) - args.skip
    if args.limit:
        total = min(total, args.limit)

    client = QdrantClient(
        host=os.getenv("QDRANT_HOST", "localhost"),
        port=int(os.getenv("QDRANT_PORT", 6333)),
        timeout=60,
    )
    prepare_collection(client, args.recreate)

    # Construir el índice HNSW mientras se cargan millones de puntos es lento:
    # se desactiva durante la carga y se restaura el umbral original al final
    # (si una corrida anterior se cortó de golpe puede haber quedado en 0, se usa el default de Qdrant)
    original_threshold = client.get_collection(COLLECTION_NAME).config.optimizer_config.indexing_threshold
    original_threshold = original_threshold or DEFAULT_INDEXING_THRESHOLD
    client.update_collection(COLLECTION_NAME, optimizers_config=OptimizersConfigDiff(indexing_threshold=0))

    print(f"Cargando modelo {MODEL_NAME}...")
    providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if args.gpu else None
    model = TextEmbedding(MODEL_NAME, providers=providers)

    start = time.time()
    done = 0
    try:
        for chunk in batched(read_books(args.books, args.skip, args.limit), CHUNK_SIZE):
            # Cada batch se rellena hasta el texto más largo que contiene: ordenar por
            # largo agrupa textos parecidos y casi duplica la velocidad del embedding
            chunk.sort(key=lambda book: len(embedding_text(book)))
            vectors = model.embed([embedding_text(book) for book in chunk], batch_size=args.batch_size)
            for batch in batched(zip(chunk, vectors), args.batch_size):
                client.upsert(COLLECTION_NAME, points=[to_point(b, v) for b, v in batch], wait=False)

            # El progreso se reporta por bloque completo, así el número sirve para --skip
            done += len(chunk)
            rate = done / (time.time() - start)
            print(f"{args.skip + done:,} / {args.skip + total:,} libros | {rate:,.0f} libros/s | "
                  f"faltan ~{format_eta((total - done) / rate)}", flush=True)
    finally:
        print("Reactivando la indexación HNSW (Qdrant la construye en segundo plano)...")
        client.update_collection(
            COLLECTION_NAME,
            optimizers_config=OptimizersConfigDiff(indexing_threshold=original_threshold),
        )

    print(f"Listo: {done:,} libros indexados en {format_eta(time.time() - start)}.")


if __name__ == "__main__":
    main()
