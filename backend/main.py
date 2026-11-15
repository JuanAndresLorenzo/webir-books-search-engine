import os
import time
import uuid
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Dict, Any
from fastembed import TextEmbedding
from qdrant_client import QdrantClient
from datetime import date
from qdrant_client.models import (
    Distance, FieldCondition, Filter, MatchAny, OrderBy, PayloadSchemaType, PointStruct, Range, VectorParams,
)
from schemas import DocumentItem, SearchQuery

app = FastAPI(title="semantic book search")

# 1. Configuración de CORS para permitir la conexión desde el Frontend (React)
app.add_middleware(
    CORSMiddleware,
    # Orígenes del frontend (Vite), separados por coma
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 2. Inicialización del modelo MiniLM (vía fastembed / ONNX Runtime, sin PyTorch)
# 'all-MiniLM-L6-v2' genera vectores de exactamente 384 dimensiones
MODEL_NAME = os.getenv("MODEL_NAME", "sentence-transformers/all-MiniLM-L6-v2")
print(f"Cargando modelo de embeddings: {MODEL_NAME}...")
model = TextEmbedding(MODEL_NAME)
print("Modelo cargado exitosamente.")


MAX_EMBED_CHARS = 1000


def embedding_text(book: dict) -> str:
    title = f"{book['title']}. " if book.get("title") else ""
    genres = f"Genre: {', '.join(book['genres'])}. " if book.get("genres") else ""
    return f"{title}{genres}{book['description']}"[:MAX_EMBED_CHARS]


def embed(text: str) -> List[float]:
    return next(model.embed([text])).tolist()

# 3. Conexión a Qdrant con Reintentos (esperando que el contenedor levante)
QDRANT_HOST = os.getenv("QDRANT_HOST", "qdrant")
QDRANT_PORT = int(os.getenv("QDRANT_PORT", 6333))
COLLECTION_NAME = "documentos_minilm"

qdrant_client = None
for i in range(5):
    try:
        qdrant_client = QdrantClient(host=QDRANT_HOST, port=QDRANT_PORT)
        # Intentar una operación simple para verificar la conexión
        qdrant_client.get_collections()
        print("Conexión exitosa con Qdrant.")
        break
    except Exception as e:
        print(f"Esperando a Qdrant... (Intento {i+1}/5). Error: {e}")
        time.sleep(3)

if not qdrant_client:
    raise RuntimeError("No se pudo establecer conexión con el contenedor de Qdrant.")

# 4. Inicialización automática de la colección en Qdrant
try:
    if not qdrant_client.collection_exists(collection_name=COLLECTION_NAME):
        print(f"Creando colección '{COLLECTION_NAME}'...")
        qdrant_client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(
                size=384,  # Dimensión exacta de all-MiniLM-L6-v2
                distance=Distance.COSINE
            ),
        )
        print(f"Colección '{COLLECTION_NAME}' creada con éxito.")
    else:
        print(f"La colección '{COLLECTION_NAME}' ya existe.")
except Exception as e:
    print(f"Error al verificar/crear la colección: {e}")

# 5. Índices de payload para poder filtrar las búsquedas por metadata (genres, year, rating).
# create_payload_index no falla si el índice ya existe, así que se puede llamar en cada arranque.
for field, schema in (
    ("genres", PayloadSchemaType.KEYWORD),
    ("year", PayloadSchemaType.INTEGER),
    ("rating", PayloadSchemaType.FLOAT),
):
    try:
        qdrant_client.create_payload_index(collection_name=COLLECTION_NAME, field_name=field, field_schema=schema)
    except Exception as e:
        print(f"No se pudo crear el índice de payload '{field}': {e}")


# --- Endpoints de la API ---


# Construye el filtro de Qdrant a partir de los campos opcionales de la búsqueda
def build_filter(search: SearchQuery) -> Filter | None:
    conditions = []
    if search.genres:
        conditions.append(FieldCondition(key="genres", match=MatchAny(any=search.genres)))
    if search.min_year is not None or search.max_year is not None:
        conditions.append(FieldCondition(key="year", range=Range(gte=search.min_year, lte=search.max_year)))
    if search.min_rating is not None:
        conditions.append(FieldCondition(key="rating", range=Range(gte=search.min_rating)))
    return Filter(must=conditions) if conditions else None

@app.get("/")
def read_root():
    return {"status": "online", "model": MODEL_NAME, "collection": COLLECTION_NAME}

# Endpoint para guardar un documento y su embedding en Qdrant
@app.post("/index")
async def index_document(item: DocumentItem):
    try:
        # Usar título, géneros y sinopsis, igual que en la carga masiva.
        vector = embed(embedding_text({**item.metadata, "description": item.text}))

        # Insertar o actualizar en Qdrant
        qdrant_client.upsert(
            collection_name=COLLECTION_NAME,
            points=[
                PointStruct(
                    # UUID derivado del ASIN del libro
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, item.id)),
                    vector=vector,
                    payload={
                        **item.metadata,
                        "text": item.text,
                        "asin": item.id,
                    }
                )
            ]
        )
        return {"status": "success", "message": f"Documento {item.id} indexado correctamente."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Endpoint para buscar por similitud vectorial (RAG / Búsqueda Semántica)
@app.post("/search")
async def search_documents(search: SearchQuery):
    try:
        # 1. Convertir la consulta de texto a un vector embedding
        query_vector = embed(search.query)

        # 2. Buscar los vectores más cercanos en Qdrant, filtrando por metadata si corresponde
        search_result = qdrant_client.query_points(
            collection_name=COLLECTION_NAME,
            query=query_vector,
            query_filter=build_filter(search),
            limit=search.limit
        ).points
        
        # 3. Formatear la respuesta
        results = []
        for hit in search_result:
            results.append({
                "id": hit.id,
                "score": hit.score,
                "text": hit.payload.get("text", ""),
                "metadata": {k: v for k, v in hit.payload.items() if k != "text"}
            })
            
        return {"query": search.query, "results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Endpoint para poblar el filtro de géneros del frontend con los valores reales del corpus
@app.get("/genres")
def list_genres(limit: int = 30):
    try:
        facet_result = qdrant_client.facet(collection_name=COLLECTION_NAME, key="genres", limit=limit)
        return {"genres": [{"name": hit.value, "count": hit.count} for hit in facet_result.hits]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Endpoint para que el frontend sepa qué años cubre realmente el corpus indexado.
# Se acota a años plausibles porque algunos libros traen un año mal parseado (ej. "9999")
# por errores de tipeo en la ficha del vendedor de Amazon.
PLAUSIBLE_YEARS = Filter(must=[FieldCondition(key="year", range=Range(gte=1000, lte=date.today().year))])

@app.get("/year-range")
def year_range():
    try:
        def edge_year(direction: str):
            points, _ = qdrant_client.scroll(
                collection_name=COLLECTION_NAME,
                scroll_filter=PLAUSIBLE_YEARS,
                order_by=OrderBy(key="year", direction=direction),
                limit=1,
                with_payload=["year"],
            )
            return points[0].payload.get("year") if points else None

        return {"min_year": edge_year("asc"), "max_year": edge_year("desc")}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
