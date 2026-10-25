from typing import Any, Dict, List, Optional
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
    # Filtros opcionales por metadata (payload de Qdrant)
    genres: Optional[List[str]] = None
    min_year: Optional[int] = None
    max_year: Optional[int] = None
    min_rating: Optional[float] = None