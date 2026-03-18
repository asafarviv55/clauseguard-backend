"""Risk assessment endpoints."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.exceptions import ClauseGuardError, ContractNotFoundError
from app.models.contract import Contract, RiskAssessment, RiskLevel
from app.models.user import User
from app.schemas.contract import RiskAssessmentOut
from app.services.risk_engine import RiskEngine

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/risk", tags=["risk"])


@router.get("/assessment/{contract_id}", response_model=RiskAssessmentOut)
async def get_risk_assessment(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RiskAssessment:
    """Get the latest risk assessment for a contract."""
    # Verify ownership
    contract_result = await db.execute(
        select(Contract).where(
            Contract.id == contract_id,
            Contract.owner_id == user.id,
        )
    )
    if contract_result.scalar_one_or_none() is None:
        raise ContractNotFoundError(str(contract_id))

    result = await db.execute(
        select(RiskAssessment)
        .where(RiskAssessment.contract_id == contract_id)
        .order_by(RiskAssessment.generated_at.desc())
        .limit(1)
    )
    assessment = result.scalar_one_or_none()
    if assessment is None:
        raise ClauseGuardError(
            "No risk assessment found. Processing may still be in progress.",
            status_code=404,
        )
    return assessment


@router.get("/assessments", response_model=list[RiskAssessmentOut])
async def list_risk_assessments(
    min_score: float = Query(0.0, ge=0, le=100),
    max_score: float = Query(100.0, ge=0, le=100),
    level: RiskLevel | None = None,
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RiskAssessment]:
    """List risk assessments across all user contracts with filters."""
    stmt = (
        select(RiskAssessment)
        .join(Contract, RiskAssessment.contract_id == Contract.id)
        .where(
            Contract.owner_id == user.id,
            RiskAssessment.overall_score >= min_score,
            RiskAssessment.overall_score <= max_score,
        )
        .order_by(RiskAssessment.overall_score.desc())
        .limit(limit)
    )
    if level:
        stmt = stmt.where(RiskAssessment.overall_level == level)

    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.post("/recalculate/{contract_id}", response_model=RiskAssessmentOut)
async def recalculate_risk(
    contract_id: uuid.UUID,
    playbook_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RiskAssessment:
    """Recalculate risk assessment with an optional custom playbook.

    Playbooks define custom risk weights and thresholds per clause type,
    allowing organisations to tailor scoring to their risk appetite.
    """
    result = await db.execute(
        select(Contract).where(
            Contract.id == contract_id,
            Contract.owner_id == user.id,
        )
    )
    contract = result.scalar_one_or_none()
    if contract is None:
        raise ContractNotFoundError(str(contract_id))

    if not contract.clauses:
        raise ClauseGuardError(
            "No clauses extracted yet. Run analysis first.",
            status_code=422,
        )

    engine = RiskEngine()
    assessment = engine.calculate_assessment(
        contract=contract,
        clauses=contract.clauses,
        playbook_id=playbook_id,
    )
    db.add(assessment)

    # Update contract aggregate fields
    contract.overall_risk_score = assessment.overall_score
    contract.overall_risk_level = assessment.overall_level

    await db.flush()
    await db.refresh(assessment)
    logger.info(
        "Risk recalculated for contract %s: score=%.1f level=%s",
        contract_id,
        assessment.overall_score,
        assessment.overall_level.value,
    )
    return assessment


@router.get("/summary")
async def risk_summary(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Aggregate risk summary across all user contracts."""
    from sqlalchemy import case, func

    result = await db.execute(
        select(
            func.count(RiskAssessment.id).label("total"),
            func.avg(RiskAssessment.overall_score).label("avg_score"),
            func.max(RiskAssessment.overall_score).label("max_score"),
            func.min(RiskAssessment.overall_score).label("min_score"),
            func.count(case((RiskAssessment.overall_level == RiskLevel.CRITICAL, 1))).label(
                "critical_count"
            ),
            func.count(case((RiskAssessment.overall_level == RiskLevel.HIGH, 1))).label(
                "high_count"
            ),
        )
        .join(Contract, RiskAssessment.contract_id == Contract.id)
        .where(Contract.owner_id == user.id)
    )
    row = result.one()
    return {
        "total_assessments": row.total,
        "average_score": round(row.avg_score, 2) if row.avg_score else None,
        "max_score": row.max_score,
        "min_score": row.min_score,
        "critical_count": row.critical_count,
        "high_count": row.high_count,
    }
