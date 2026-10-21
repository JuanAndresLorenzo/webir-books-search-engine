from typing import Any, Dict
from pydantic import BaseModel

# --- Modelos de Datos (Pydantic) ---
class DocumentItem(BaseModel):
    # id de Qdrant es un UUID derivado del ASIN (texto identificador del libro)
    id: str
    text: str
    metadata: Dict[str, Any] = {}

class SearchQuery(BaseModel):
    query: str
    limit: int = 3