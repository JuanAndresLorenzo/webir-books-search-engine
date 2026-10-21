import os
import time
import uuid
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Dict, Any
from fastembed import TextEmbedding
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams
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


# --- Endpoints de la API ---

@app.get("/")
def read_root():
    return {"status": "online", "model": MODEL_NAME, "collection": COLLECTION_NAME}

# Endpoint para guardar un documento y su embedding en Qdrant
@app.post("/index")
async def index_document(item: DocumentItem):
    try:
        # Generar el vector embedding a partir del texto
        vector = embed(item.text)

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

        # 2. Buscar los vectores más cercanos en Qdrant
        search_result = qdrant_client.query_points(
            collection_name=COLLECTION_NAME,
            query=query_vector,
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
