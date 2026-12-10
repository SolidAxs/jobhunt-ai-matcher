"""Casos de uso para lectura y actualización atómica de config/base_cv.yaml y synonyms_map.json."""

from __future__ import annotations

from app.domain.models.cv import (
    CVConfigResponse,
    CVConfigUpdateRequest,
    SynonymsResponse,
    SynonymsUpdateRequest,
)
from app.infrastructure.database.repositories import ConfigRepository


class ManageConfigUseCase:
    def __init__(self, config_repo: ConfigRepository) -> None:
        self._repo = config_repo

    def get_cv(self) -> CVConfigResponse:
        config, raw_yaml, config_hash = self._repo.load_cv()
        return CVConfigResponse(config=config, raw_yaml=raw_yaml, hash=config_hash)

    def update_cv(self, request: CVConfigUpdateRequest) -> CVConfigResponse:
        config, raw_yaml, config_hash = self._repo.save_cv(
            raw_yaml=request.raw_yaml,
            config=request.config,
        )
        return CVConfigResponse(config=config, raw_yaml=raw_yaml, hash=config_hash)

    def get_synonyms(self) -> SynonymsResponse:
        return SynonymsResponse(synonyms=self._repo.load_synonyms())

    def update_synonyms(self, request: SynonymsUpdateRequest) -> SynonymsResponse:
        saved = self._repo.save_synonyms(request.synonyms)
        return SynonymsResponse(synonyms=saved)
