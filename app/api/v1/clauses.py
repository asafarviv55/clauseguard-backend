"""Clause management endpoints."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.exceptions import ClauseGuardError
from app.models.contract import Clause, ClauseType, Contract, RiskLevel
from app.models.user import User
from app.schemas.contract import ClauseOut, ClauseUpdate, SimilarClauseQuery
from app.services.embedding_service import EmbeddingService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/clauses", tags=["clauses"])


@router.get("/", response_model=list[ClauseOut])
async def list_clauses(
    contract_id: uuid.UUID = Query(...),
    clause_type: ClauseType | None = None,
    risk_level: RiskLevel | None = None,
    flagged_only: bool = False,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Clause]:
    """List clauses for a given contract, with optional filters."""
    # Verify ownership
    contract_result = await db.execute(
        select(Contract.id).where(
            Contract.id == contract_id,
            Contract.owner_id == user.id,
        )
    )
    if contract_result.scalar_one_or_none() is None:
        raise ClauseGuardError("Contract not found", status_code=404)

    stmt = select(Clause).where(Clause.contract_id == contract_id)
    if clause_type:
        stmt = stmt.where(Clause.clause_type == clause_type)
    if risk_level:
        stmt = stmt.where(Clause.risk_level == risk_level)
    if flagged_only:
        stmt = stmt.where(Clause.is_flagged.is_(True))

    stmt = stmt.order_by(Clause.risk_score.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.get("/{clause_id}", response_model=ClauseOut)
async def get_clause(
    clause_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Clause:
    """Retrieve a single clause by ID."""
    result = await db.execute(
        select(Clause)
        .join(Contract, Clause.contract_id == Contract.id)
        .where(Clause.id == clause_id, Contract.owner_id == user.id)
    )
    clause = result.scalar_one_or_none()
    if clause is None:
        raise ClauseGuardError("Clause not found", status_code=404)
    return clause


@router.patch("/{clause_id}", response_model=ClauseOut)
async def update_clause(
    clause_id: uuid.UUID,
    body: ClauseUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Clause:
    """Update clause metadata (flag, risk level, suggested revision)."""
    result = await db.execute(
        select(Clause)
        .join(Contract, Clause.contract_id == Contract.id)
        .where(Clause.id == clause_id, Contract.owner_id == user.id)
    )
    clause = result.scalar_one_or_none()
    if clause is None:
        raise ClauseGuardError("Clause not found", status_code=404)

    update_data = body.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(clause, field, value)

    await db.flush()
    await db.refresh(clause)
    logger.info("Clause %s updated: %s", clause_id, update_data)
    return clause


@router.post("/similar", response_model=list[ClauseOut])
async def find_similar_clauses(
    body: SimilarClauseQuery,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Clause]:
    """Find semantically similar clauses using pgvector cosine similarity.

    Useful for comparing clause language against a known clause library.
    """
    embedding_service = EmbeddingService()
    clauses = await embedding_service.find_similar(
        db=db,
        text=body.text,
        user_id=user.id,
        clause_type=body.clause_type,
        limit=body.limit,
    )
    return clauses
