# webir-books-search-engine
A book search engine based on book semantics.

## Requisitos

- Docker (para Qdrant, la API y el front)
- Python 3.10+ para los scripts de datos, en un venv:

```bash
python3 -m venv .venv
source .venv/bin/activate          # en Windows: .venv\Scripts\activate
pip install "qdrant-client[fastembed]==1.19.1"
```

Para indexar con GPU (NVIDIA + CUDA) usar un venv aparte con la versión de ONNX Runtime para CUDA:

```bash
python3 -m venv .venv-gpu
source .venv-gpu/bin/activate
pip install "qdrant-client==1.19.1" fastembed-gpu "onnxruntime-gpu[cuda,cudnn]"
```

## Datos: Amazon Reviews 2023 (Books)

El corpus sale de `meta_Books.jsonl.gz` del dataset [Amazon Reviews 2023](https://amazon-reviews-2023.github.io/)

```bash

# 1. Filtrar y normalizar (1 millon de libros en inglés, con sinopsis,
#    con al menos 10 reseñas y sin categorías técnicas, ordenados por reseñas).
python backend/parse_amazon.py meta_Books.jsonl.gz amazon.jsonl

# 2. Levantar todo
docker compose up -d

# 3. Indexar
python backend/index_books.py amazon.jsonl --recreate         # --gpu si hay GPU
```

Los vectores quedan en el volumen de Docker del Qdrant de la máquina donde se indexa. Si se indexa
en otra máquina, hay que levantar la app ahí o mover la colección con un snapshot de Qdrant.
