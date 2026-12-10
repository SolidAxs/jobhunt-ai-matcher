"""Endpoint de catálogo de proveedores LLM configurados (/api/v1/llm/providers)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import get_llm_router
from app.domain.models.search import LLMProvidersResponse
from app.infrastructure.llm.factory import LLMRouter

router = APIRouter(prefix="/api/v1/llm", tags=["LLM"])


@router.get("/providers", response_model=LLMProvidersResponse)
async def list_llm_providers(
    llm_router: LLMRouter = Depends(get_llm_router),
) -> LLMProvidersResponse:
    """Retorna proveedores LLM disponibles y configurados sin exponer API keys."""
    return llm_router.list_providers()
