"""FastAPI routes for tenant-scoped RAG, multi-agent AI assistant, and analytics KPIs."""

from datetime import date

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.core.security import (
    AuthenticatedUser,
    Permission,
    require_permissions,
)
from app.modules.ai_assistant.agents import AgentInvocationResult, AgentType, MultiAgentOrchestrator
from app.modules.ai_assistant.llm_gateway import LLMProvider
from app.modules.ai_assistant.rag_service import TenantRagService
from app.modules.analytics.service import AnalyticsService

router = APIRouter(tags=["AI Assistant & Analytics"])

_rag_service = TenantRagService()
_orchestrator = MultiAgentOrchestrator()
_analytics_service = AnalyticsService()


class RagIngestRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)


class RagSearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)


class AgentQueryRequest(BaseModel):
    agent: AgentType = "administration"
    query: str = Field(min_length=1)
    provider: LLMProvider | None = None


@router.post(
    "/ai/rag/documents",
    status_code=status.HTTP_201_CREATED,
    summary="Ingest a tenant-scoped knowledge base document",
)
async def ingest_rag_doc(
    payload: RagIngestRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.KNOWLEDGE_BASE_WRITE)),  # noqa: B008
) -> dict[str, object]:
    chunks = await _rag_service.ingest_document(
        hospital_id=actor.hospital_id,
        title=payload.title,
        content=payload.content,
    )
    return {
        "hospital_id": actor.hospital_id,
        "title": payload.title,
        "chunks_created": len(chunks),
    }


@router.post(
    "/ai/rag/search",
    summary="Search tenant-scoped knowledge base chunks",
)
async def search_rag_docs(
    payload: RagSearchRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.KNOWLEDGE_BASE_READ)),  # noqa: B008
) -> list[dict[str, object]]:
    matches = await _rag_service.similarity_search(
        hospital_id=actor.hospital_id,
        query=payload.query,
        top_k=payload.top_k,
    )
    return [
        {
            "id": str(m.id),
            "hospital_id": str(m.hospital_id),
            "title": m.title,
            "chunk_index": m.chunk_index,
            "content": m.content,
            "score": m.score,
        }
        for m in matches
    ]


@router.post(
    "/ai/agents/invoke",
    response_model=AgentInvocationResult,
    summary="Invoke an RBAC-gated, tenant-scoped LangChain domain agent",
)
async def invoke_agent(
    payload: AgentQueryRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.AI_ASSISTANT_USE)),  # noqa: B008
) -> AgentInvocationResult:
    return await _orchestrator.invoke(
        actor=actor,
        agent=payload.agent,
        query=payload.query,
        provider=payload.provider,
    )


@router.get(
    "/analytics/kpis",
    summary="Return tenant-scoped operational KPIs with decision-support labeling",
)
async def get_tenant_kpis(
    department: str | None = Query(default=None),  # noqa: B008
    start_date: date | None = Query(default=None),  # noqa: B008
    end_date: date | None = Query(default=None),  # noqa: B008
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_READ)),  # noqa: B008
) -> dict[str, object]:
    summary = _analytics_service.get_kpi_summary(
        hospital_id=actor.hospital_id,
        department=department,
        start_date=start_date,
        end_date=end_date,
    )
    forecast = _analytics_service.predict_demand(
        hospital_id=actor.hospital_id,
        department=department,
    )
    return {
        "summary": summary.model_dump(mode="json"),
        "predictive_advisory": forecast.model_dump(mode="json"),
    }
