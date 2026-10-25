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
en otra máquina, hay que levantar la app ahí o mover la colección con un snapshot de Qdrant (ver abajo).

## Usar un snapshot ya indexado (recomendado para el resto del equipo)

Indexar el millón de libros tarda bastante incluso con GPU. Para no repetir el proceso en cada máquina,
quien ya indexó puede compartir un snapshot de la colección y el resto lo restaura directo, sin bajar
el dump de Amazon ni instalar nada de Python.

**Quien ya tiene la colección indexada:**

```bash
# 1. Crear el snapshot (con el stack levantado)
curl -X POST http://localhost:6333/collections/documentos_minilm/snapshots

# 2. Descargarlo (usar el nombre de archivo que devolvió el paso anterior)
curl -o documentos_minilm.snapshot http://localhost:6333/collections/documentos_minilm/snapshots/<nombre-del-snapshot>
```

El archivo pesa varios GB (~3 GB con el corpus completo de Amazon), así que no va al repo: se comparte
por Drive, un disco de red, etc.

**El resto del equipo**, con el repo clonado y `documentos_minilm.snapshot` ya descargado:

```bash
# 1. Levantar Qdrant (vacío, sin indexar nada)
docker compose up -d qdrant

# 2. Restaurar el snapshot: crea la colección directo, con todos los vectores y el payload
curl -X POST "http://localhost:6333/collections/documentos_minilm/snapshots/upload?wait=true" \
  -F "snapshot=@documentos_minilm.snapshot"

# 3. Levantar el resto del stack
docker compose up --build
```

Y ya queda funcionando en http://localhost:5173 sin pasar por `parse_amazon.py` ni `index_books.py`.
