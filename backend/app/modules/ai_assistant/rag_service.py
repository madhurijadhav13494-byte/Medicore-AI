"""Tenant-scoped RAG document ingestion, chunking, and pgvector similarity retrieval."""

import math
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.core.tenancy import assert_resource_tenant, validate_hospital_id
from app.modules.ai_assistant.llm_gateway import LLMGateway


class RagDocumentChunk(BaseModel):
    """A single embedded document chunk scoped to one hospital tenant."""

    chunk_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    document_id: uuid.UUID
    hospital_id: str
    title: str
    chunk_index: int
    content: str
    embedding: list[float]
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RagSearchResult(BaseModel):
    """Similarity search result returned by tenant-scoped RAG retrieval."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    hospital_id: str
    title: str
    content: str
    score: float


def chunk_text(text: str, *, chunk_size: int = 400, overlap: int = 50) -> list[str]:
    """Split text into overlapping character windows for RAG indexing."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    if chunk_size <= overlap:
        raise ValueError("chunk_size must be greater than overlap")

    chunks: list[str] = []
    start = 0
    step = chunk_size - overlap
    while start < len(cleaned):
        chunks.append(cleaned[start : start + chunk_size])
        start += step
    return chunks


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class TenantRagService:
    """Tenant-isolated RAG ingestion and pgvector-compatible similarity retrieval."""

    def __init__(self, gateway: LLMGateway | None = None) -> None:
        self._gateway = gateway or LLMGateway()
        self._chunks: list[RagDocumentChunk] = []

    def clear(self) -> None:
        self._chunks.clear()

    async def ingest_document(
        self,
        *,
        hospital_id: str,
        title: str,
        content: str,
        document_id: uuid.UUID | None = None,
        chunk_size: int = 400,
        overlap: int = 50,
    ) -> list[RagDocumentChunk]:
        clean_hospital = validate_hospital_id(hospital_id)
        doc_id = document_id or uuid.uuid4()
        pieces = chunk_text(content, chunk_size=chunk_size, overlap=overlap)
        stored: list[RagDocumentChunk] = []
        for idx, piece in enumerate(pieces):
            vec = await self._gateway.generate_embedding(
                hospital_id=clean_hospital,
                text=piece,
            )
            chunk = RagDocumentChunk(
                document_id=doc_id,
                hospital_id=clean_hospital,
                title=title.strip(),
                chunk_index=idx,
                content=piece,
                embedding=vec,
            )
            self._chunks.append(chunk)
            stored.append(chunk)
        return stored

    async def similarity_search(
        self,
        *,
        hospital_id: str,
        query: str,
        top_k: int = 5,
    ) -> list[RagSearchResult]:
        clean_hospital = validate_hospital_id(hospital_id)
        query_vec = await self._gateway.generate_embedding(
            hospital_id=clean_hospital,
            text=query,
        )
        scored: list[RagSearchResult] = []
        for chunk in self._chunks:
            if chunk.hospital_id != clean_hospital:
                continue
            assert_resource_tenant(chunk.hospital_id, clean_hospital, allow_super_admin=False)
            score = _cosine_similarity(query_vec, chunk.embedding)
            scored.append(
                RagSearchResult(
                    chunk_id=chunk.chunk_id,
                    document_id=chunk.document_id,
                    hospital_id=chunk.hospital_id,
                    title=chunk.title,
                    content=chunk.content,
                    score=score,
                )
            )
        scored.sort(key=lambda r: r.score, reverse=True)
        return scored[: max(1, top_k)]
