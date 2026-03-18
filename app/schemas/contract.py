"""Contract-related Pydantic v2 schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.contract import ClauseType, ContractStatus, RiskLevel


# ── Contract schemas ──────────────────────────────────────────────────────────


class ContractCreate(BaseModel):
    """Metadata supplied when uploading a contract."""

    model_config = ConfigDict(strict=True)

    title: str = Field(min_length=1, max_length=500)
    language: str = Field(default="en", max_length=10)


class ContractOut(BaseModel):
    """Full contract read model."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    filename: str
    file_size_bytes: int
    mime_type: str
    status: ContractStatus
    summary: str | None = None
    overall_risk_score: float | None = None
    overall_risk_level: RiskLevel | None = None
    page_count: int | None = None
    language: str
    error_message: str | None = None
    clauses: list[ClauseOut] = Field(default_factory=list)
    risk_assessments: list[RiskAssessmentOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ContractListOut(BaseModel):
    """Lightweight contract for list views (CQRS read projection)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    filename: str
    status: ContractStatus
    overall_risk_score: float | None = None
    overall_risk_level: RiskLevel | None = None
    page_count: int | None = None
    created_at: datetime


class ContractStatusUpdate(BaseModel):
    """WebSocket progress message."""

    contract_id: uuid.UUID
    status: ContractStatus
    progress_pct: int = Field(ge=0, le=100)
    message: str = ""


# ── Clause schemas ────────────────────────────────────────────────────────────


class ClauseOut(BaseModel):
    """Clause read model."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    contract_id: uuid.UUID
    clause_type: ClauseType
    title: str
    text: str
    section_reference: str | None = None
    page_number: int | None = None
    risk_level: RiskLevel
    risk_score: float
    risk_explanation: str | None = None
    suggested_revision: str | None = None
    is_flagged: bool
    created_at: datetime


class ClauseUpdate(BaseModel):
    """Partial update for a clause."""

    is_flagged: bool | None = None
    risk_level: RiskLevel | None = None
    suggested_revision: str | None = None


# ── Risk assessment schemas ──────────────────────────────────────────────────


class RiskAssessmentOut(BaseModel):
    """Risk assessment read model."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    contract_id: uuid.UUID
    overall_score: float
    overall_level: RiskLevel
    category_scores: dict
    key_findings: list
    recommendations: list
    playbook_id: str | None = None
    generated_at: datetime


class SimilarClauseQuery(BaseModel):
    """Query for finding semantically similar clauses."""

    model_config = ConfigDict(strict=True)

    text: str = Field(min_length=10, max_length=5000)
    clause_type: ClauseType | None = None
    limit: int = Field(default=10, ge=1, le=50)


# Forward reference resolution
ContractOut.model_rebuild()
