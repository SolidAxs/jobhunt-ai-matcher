"""Endpoints de generación bilingüe ES/EN y descargas individuales o ZIP."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, StreamingResponse

from app.api.dependencies import get_generate_docs_uc, get_job_repo
from app.application.use_cases.generate_documents import GenerateDocumentsUseCase
from app.core.exceptions import NotFoundError
from app.core.paths import sanitize_filename_segment
from app.domain.models.document import (
    GenerateDocumentsRequest,
    GenerationBundleResponse,
)
from app.infrastructure.database.repositories import JobRepository

router = APIRouter(prefix="/api/v1/jobs", tags=["Documents"])


@router.post("/{job_id}/generate", response_model=GenerationBundleResponse)
async def generate_documents(
    job_id: str,
    payload: GenerateDocumentsRequest,
    uc: GenerateDocumentsUseCase = Depends(get_generate_docs_uc),
) -> GenerationBundleResponse:
    return await uc.execute(job_id, payload)


@router.get("/{job_id}/documents/{doc_id}/download")
async def download_document(
    job_id: str,
    doc_id: str,
    repo: JobRepository = Depends(get_job_repo),
) -> FileResponse:
    doc = await repo.get_document(job_id, doc_id)
    if doc is None:
        raise NotFoundError(f"Documento '{doc_id}' no encontrado para la vacante '{job_id}'.")
    pdf_path = Path(doc.file_path)
    if not pdf_path.exists():
        raise NotFoundError(f"El archivo PDF '{doc.file_name}' no existe en disco.")
    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=doc.file_name,
    )


@router.get("/{job_id}/documents/zip")
async def download_documents_zip(
    job_id: str,
    repo: JobRepository = Depends(get_job_repo),
) -> StreamingResponse:
    job = await repo.get_by_id(job_id)
    if job is None:
        raise NotFoundError(f"Vacante '{job_id}' no encontrada.")
    existing_files = [Path(d.file_path) for d in job.documents if Path(d.file_path).exists()]
    if not existing_files:
        raise NotFoundError("No hay documentos PDF generados para esta vacante.")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in existing_files:
            zf.write(file_path, arcname=file_path.name)
    buffer.seek(0)

    company_slug = sanitize_filename_segment(job.company, max_length=30, fallback="Empresa")
    role_slug = sanitize_filename_segment(job.title, max_length=35, fallback="Puesto")
    zip_name = f"Postulacion_{company_slug}_{role_slug}.zip"

    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )
