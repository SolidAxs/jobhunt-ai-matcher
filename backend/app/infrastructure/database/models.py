"""Modelos ORM SQLite (SQLAlchemy 2.0) siguiendo exactamente docs/architecture.md."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.database.session import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid_str() -> str:
    return str(uuid4())


class SearchRunORM(Base):
    __tablename__ = "search_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    keywords_json: Mapped[str] = mapped_column(Text, nullable=False)
    portals_json: Mapped[str] = mapped_column(Text, nullable=False)
    language_filter: Mapped[str] = mapped_column(String(16), nullable=False)
    modalities_filter_json: Mapped[str] = mapped_column(Text, nullable=False)
    min_match_score: Mapped[int] = mapped_column(Integer, nullable=False, default=70)
    headless: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    portal_status_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    total_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_matched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    job_offers: Mapped[list["JobOfferORM"]] = relationship(back_populates="search_run")
    debug_artifacts: Mapped[list["ScrapeDebugArtifactORM"]] = relationship(back_populates="search_run")


class JobOfferORM(Base):
    __tablename__ = "job_offers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    search_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("search_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    portal: Mapped[str] = mapped_column(String(32), nullable=False)
    source_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    dedup_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    company: Mapped[str] = mapped_column(Text, nullable=False, default="Confidencial")
    salary_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    location_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_full: Mapped[str] = mapped_column(Text, nullable=False)
    published_at_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    tracking_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pendiente", index=True
    )
    user_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    search_run: Mapped[SearchRunORM | None] = relationship(back_populates="job_offers")
    match: Mapped["JobMatchORM | None"] = relationship(
        back_populates="job_offer",
        uselist=False,
        cascade="all, delete-orphan",
    )
    documents: Mapped[list["GeneratedDocumentORM"]] = relationship(
        back_populates="job_offer",
        cascade="all, delete-orphan",
    )


class JobMatchORM(Base):
    __tablename__ = "job_matches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    job_offer_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("job_offers.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    cv_config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    llm_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    llm_model: Mapped[str] = mapped_column(String(128), nullable=False)
    match_score: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    encaja: Mapped[bool] = mapped_column(Boolean, nullable=False)
    modalidad_detectada: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    evidencia_modalidad: Mapped[str] = mapped_column(Text, nullable=False)
    idioma_detectado: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    skills_coincidentes_json: Mapped[str] = mapped_column(Text, nullable=False)
    brechas_detectadas_json: Mapped[str] = mapped_column(Text, nullable=False)
    transferable_bridges_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    razonamiento_breve: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    job_offer: Mapped[JobOfferORM] = relationship(back_populates="match")


class GeneratedDocumentORM(Base):
    __tablename__ = "generated_documents"
    __table_args__ = (
        UniqueConstraint("job_offer_id", "doc_type", "language", name="uq_job_doc_lang"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    job_offer_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("job_offers.id", ondelete="CASCADE"),
        nullable=False,
    )
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False)
    language: Mapped[str] = mapped_column(String(8), nullable=False)
    ats_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    llm_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    llm_model: Mapped[str] = mapped_column(String(128), nullable=False)
    output_dir: Mapped[str] = mapped_column(Text, nullable=False)
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    keywords_injected_json: Mapped[str] = mapped_column(Text, nullable=False)
    adapted_payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    plain_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    job_offer: Mapped[JobOfferORM] = relationship(back_populates="documents")


class ScrapeDebugArtifactORM(Base):
    __tablename__ = "scrape_debug_artifacts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    search_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("search_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    portal: Mapped[str] = mapped_column(String(32), nullable=False)
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    error_type: Mapped[str] = mapped_column(String(32), nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    screenshot_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    search_run: Mapped[SearchRunORM | None] = relationship(back_populates="debug_artifacts")
