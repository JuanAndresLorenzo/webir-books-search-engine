"""Mide cuántos libros/s embebe MiniLM en esta máquina, para elegir --gpu y --batch-size de index_books.py.

Usa el mismo modelo y el mismo recorte de texto que index_books.py, y no necesita Qdrant.

Uso (con el venv de GPU, ver index_books.py):
    python backend/bench_embeddings.py books_short.jsonl
    python backend/bench_embeddings.py books_short.jsonl --batch-sizes 64 128 256 512 --cpu
"""
import argparse
import itertools
import json
import os
import sys
import time

import onnxruntime
from fastembed import TextEmbedding

sys.path.insert(0, os.path.dirname(__file__))
from index_books import MODEL_NAME, embedding_text  # noqa: E402


def benchmark(texts: list[str], providers: list[str], batch_size: int) -> float:
    model = TextEmbedding(MODEL_NAME, providers=providers)
    list(model.embed(texts[:256], batch_size=batch_size))  # calentamiento (carga de kernels CUDA)
    start = time.time()
    for _ in model.embed(texts, batch_size=batch_size):
        pass
    return len(texts) / (time.time() - start)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("books", help="ruta a un .jsonl de libros")
    parser.add_argument("--n", type=int, default=5000, help="cantidad de libros a embeber por prueba")
    parser.add_argument("--batch-sizes", type=int, nargs="+", default=[32, 64, 128, 256])
    parser.add_argument("--cpu", action="store_true", help="medir también la CPU (batch 64) como referencia")
    args = parser.parse_args()

    with open(args.books, encoding="utf-8") as f:
        books = [json.loads(line) for line in itertools.islice(f, args.n)]
    # Igual que index_books.py: ordenar por largo para que los batches se rellenen poco
    texts = sorted((embedding_text(book) for book in books), key=len)

    onnxruntime.preload_dlls()
    gpu = "CUDAExecutionProvider" in onnxruntime.get_available_providers()
    print(f"{len(texts):,} libros | CUDA disponible: {gpu}", flush=True)

    runs = [("cpu", ["CPUExecutionProvider"], 64)] if args.cpu or not gpu else []
    if gpu:
        runs += [("gpu", ["CUDAExecutionProvider", "CPUExecutionProvider"], bs) for bs in args.batch_sizes]

    for name, providers, batch_size in runs:
        try:
            rate = benchmark(texts, providers, batch_size)
            print(f"{name} batch {batch_size:>4}: {rate:8,.0f} libros/s", flush=True)
        except Exception as e:  # p. ej. falta de VRAM con batches grandes
            print(f"{name} batch {batch_size:>4}: falló ({type(e).__name__}: {e})", flush=True)


if __name__ == "__main__":
    main()
