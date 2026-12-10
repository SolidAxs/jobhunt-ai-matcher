"""Endpoints para visualizar y editar config/base_cv.yaml y config/synonyms_map.json."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import get_manage_config_uc
from app.application.use_cases.manage_config import ManageConfigUseCase
from app.domain.models.cv import (
    CVConfigResponse,
    CVConfigUpdateRequest,
    SynonymsResponse,
    SynonymsUpdateRequest,
)

router = APIRouter(prefix="/api/v1/config", tags=["Config"])


@router.get("/cv", response_model=CVConfigResponse)
async def get_cv_config(
    uc: ManageConfigUseCase = Depends(get_manage_config_uc),
) -> CVConfigResponse:
    return uc.get_cv()


@router.put("/cv", response_model=CVConfigResponse)
async def update_cv_config(
    payload: CVConfigUpdateRequest,
    uc: ManageConfigUseCase = Depends(get_manage_config_uc),
) -> CVConfigResponse:
    return uc.update_cv(payload)


@router.get("/synonyms", response_model=SynonymsResponse)
async def get_synonyms_config(
    uc: ManageConfigUseCase = Depends(get_manage_config_uc),
) -> SynonymsResponse:
    return uc.get_synonyms()


@router.put("/synonyms", response_model=SynonymsResponse)
async def update_synonyms_config(
    payload: SynonymsUpdateRequest,
    uc: ManageConfigUseCase = Depends(get_manage_config_uc),
) -> SynonymsResponse:
    return uc.update_synonyms(payload)
