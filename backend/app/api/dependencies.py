"""Inyección de dependencias FastAPI usando app.state para facilitar overrides en tests."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.use_cases.analyze_manual_job import AnalyzeManualJobUseCase
from app.application.use_cases.generate_documents import GenerateDocumentsUseCase
from app.application.use_cases.manage_config import ManageConfigUseCase
from app.application.use_cases.match_job import MatchJobUseCase
from app.application.use_cases.run_job_search import RunJobSearchUseCase
from app.core.config import Settings
from app.domain.ports.job_scraper import BaseJobScraper
from app.domain.ports.pdf_generator import BasePDFGenerator
from app.infrastructure.database.repositories import ConfigRepository, JobRepository
from app.infrastructure.database.search_repository import (
    DebugArtifactRepository,
    SearchRunRepository,
)
from app.infrastructure.database.session import DatabaseManager
from app.infrastructure.llm.factory import LLMRouter
from app.infrastructure.playwright_manager import PlaywrightManager


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db_manager(request: Request) -> DatabaseManager:
    return request.app.state.db_manager


async def get_db_session(
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> AsyncIterator[AsyncSession]:
    async with db_manager.session_factory() as session:
        yield session


def get_config_repo(request: Request) -> ConfigRepository:
    return request.app.state.config_repo


def get_llm_router(request: Request) -> LLMRouter:
    return request.app.state.llm_router


def get_playwright_manager(request: Request) -> PlaywrightManager:
    return request.app.state.playwright_manager


def get_pdf_generator(request: Request) -> BasePDFGenerator:
    return request.app.state.pdf_generator


def get_job_repo(session: AsyncSession = Depends(get_db_session)) -> JobRepository:
    return JobRepository(session)


def get_manage_config_uc(
    config_repo: ConfigRepository = Depends(get_config_repo),
) -> ManageConfigUseCase:
    return ManageConfigUseCase(config_repo)


def get_match_job_uc(
    job_repo: JobRepository = Depends(get_job_repo),
    config_repo: ConfigRepository = Depends(get_config_repo),
    llm_router: LLMRouter = Depends(get_llm_router),
) -> MatchJobUseCase:
    return MatchJobUseCase(
        job_repo=job_repo,
        config_repo=config_repo,
        llm_router=llm_router,
    )


def get_analyze_manual_uc(
    job_repo: JobRepository = Depends(get_job_repo),
    match_uc: MatchJobUseCase = Depends(get_match_job_uc),
    playwright_manager: PlaywrightManager = Depends(get_playwright_manager),
) -> AnalyzeManualJobUseCase:
    return AnalyzeManualJobUseCase(
        job_repo=job_repo,
        match_use_case=match_uc,
        playwright_manager=playwright_manager,
    )


def get_generate_docs_uc(
    request: Request,
    job_repo: JobRepository = Depends(get_job_repo),
    config_repo: ConfigRepository = Depends(get_config_repo),
    llm_router: LLMRouter = Depends(get_llm_router),
    pdf_generator: BasePDFGenerator = Depends(get_pdf_generator),
) -> GenerateDocumentsUseCase:
    return GenerateDocumentsUseCase(
        job_repo=job_repo,
        config_repo=config_repo,
        llm_router=llm_router,
        pdf_generator=pdf_generator,
        outputs_root=request.app.state.outputs_root,
    )


def get_search_run_repo(session: AsyncSession = Depends(get_db_session)) -> SearchRunRepository:
    return SearchRunRepository(session)


def get_debug_artifact_repo(session: AsyncSession = Depends(get_db_session)) -> DebugArtifactRepository:
    return DebugArtifactRepository(session)


def get_scraper_registry(request: Request) -> dict[str, BaseJobScraper]:
    return request.app.state.scraper_registry


def get_run_job_search_uc(
    db_manager: DatabaseManager = Depends(get_db_manager),
    config_repo: ConfigRepository = Depends(get_config_repo),
    llm_router: LLMRouter = Depends(get_llm_router),
    scrapers: dict[str, BaseJobScraper] = Depends(get_scraper_registry),
) -> RunJobSearchUseCase:
    return RunJobSearchUseCase(
        db_manager=db_manager,
        config_repo=config_repo,
        llm_router=llm_router,
        scrapers=scrapers,
        max_concurrent_portals=2,
    )
