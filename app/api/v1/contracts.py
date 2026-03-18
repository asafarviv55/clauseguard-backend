"""Contract CRUD, upload, and analysis endpoints."""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.config import get_settings
from app.core.exceptions import (
    ContractNotFoundError,
    FileTooLargeError,
    UnsupportedFileTypeError,
)
from app.models.contract import Contract, ContractStatus
from app.models.user import User
from app.schemas.contract import ContractListOut, ContractOut, ContractStatusUpdate
from app.tasks.contract_tasks import process_contract_pipeline

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/contracts", tags=["contracts"])

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@router.post("/upload", response_model=ContractOut, status_code=201)
async def upload_contract(
    title: str = Form(...),
    language: str = Form(default="en"),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Contract:
    """Upload a contract document and trigger the processing pipeline.

    Accepts PDF or DOCX files up to the configured size limit.
    Returns immediately; processing runs asynchronously via Celery.
    """
    settings = get_settings()

    # Validate MIME type
    if file.content_type not in ALLOWED_MIME_TYPES:
        raise UnsupportedFileTypeError(file.content_type or "unknown")

    # Read file and validate size
    contents = await file.read()
    size_mb = len(contents) / (1024 * 1024)
    if size_mb > settings.max_upload_size_mb:
        raise FileTooLargeError(size_mb, settings.max_upload_size_mb)

    # Persist to disk
    upload_dir = Path(settings.upload_dir) / str(user.id)
    upload_dir.mkdir(parents=True, exist_ok=True)
    file_id = uuid.uuid4()
    ext = os.path.splitext(file.filename or "doc")[1]
    file_path = upload_dir / f"{file_id}{ext}"
    file_path.write_bytes(contents)

    # Create DB record
    contract = Contract(
        owner_id=user.id,
        title=title,
        filename=file.filename or "untitled",
        file_path=str(file_path),
        file_size_bytes=len(contents),
        mime_type=file.content_type or "application/octet-stream",
        status=ContractStatus.UPLOADED,
        language=language,
    )
    db.add(contract)
    await db.flush()
    await db.refresh(contract)

    # Dispatch async processing pipeline
    process_contract_pipeline.delay(str(contract.id))
    logger.info("Contract %s uploaded, pipeline dispatched", contract.id)

    return contract


@router.get("/", response_model=list[ContractListOut])
async def list_contracts(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    status_filter: ContractStatus | None = Query(None, alias="status"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Contract]:
    """List contracts owned by the current user with pagination and optional status filter."""
    stmt = (
        select(Contract)
        .where(Contract.owner_id == user.id)
        .order_by(Contract.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    if status_filter:
        stmt = stmt.where(Contract.status == status_filter)

    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.get("/stats")
async def contract_stats(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Return aggregate statistics for the user's contracts."""
    base = select(Contract).where(Contract.owner_id == user.id)

    total_result = await db.execute(
        select(func.count()).select_from(base.subquery())
    )
    total = total_result.scalar() or 0

    completed_result = await db.execute(
        select(func.count()).select_from(
            base.where(Contract.status == ContractStatus.COMPLETED).subquery()
        )
    )
    completed = completed_result.scalar() or 0

    avg_risk_result = await db.execute(
        select(func.avg(Contract.overall_risk_score)).where(
            Contract.owner_id == user.id,
            Contract.overall_risk_score.is_not(None),
        )
    )
    avg_risk = avg_risk_result.scalar()

    return {
        "total_contracts": total,
        "completed": completed,
        "processing": total - completed,
        "average_risk_score": round(avg_risk, 2) if avg_risk else None,
    }


@router.get("/{contract_id}", response_model=ContractOut)
async def get_contract(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Contract:
    """Retrieve a single contract with all clauses and risk assessments."""
    result = await db.execute(
        select(Contract).where(
            Contract.id == contract_id,
            Contract.owner_id == user.id,
        )
    )
    contract = result.scalar_one_or_none()
    if contract is None:
        raise ContractNotFoundError(str(contract_id))
    return contract


@router.delete("/{contract_id}", status_code=204)
async def delete_contract(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """Delete a contract and its associated file."""
    result = await db.execute(
        select(Contract).where(
            Contract.id == contract_id,
            Contract.owner_id == user.id,
        )
    )
    contract = result.scalar_one_or_none()
    if contract is None:
        raise ContractNotFoundError(str(contract_id))

    # Remove file from disk
    file_path = Path(contract.file_path)
    if file_path.exists():
        file_path.unlink()

    await db.delete(contract)
    logger.info("Contract %s deleted", contract_id)


@router.post("/{contract_id}/reanalyze", response_model=ContractOut)
async def reanalyze_contract(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Contract:
    """Re-trigger the analysis pipeline for an existing contract."""
    result = await db.execute(
        select(Contract).where(
            Contract.id == contract_id,
            Contract.owner_id == user.id,
        )
    )
    contract = result.scalar_one_or_none()
    if contract is None:
        raise ContractNotFoundError(str(contract_id))

    contract.status = ContractStatus.UPLOADED
    contract.error_message = None
    await db.flush()
    await db.refresh(contract)

    process_contract_pipeline.delay(str(contract.id))
    logger.info("Contract %s re-analysis triggered", contract_id)
    return contract


# ── WebSocket for real-time progress ─────────────────────────────────────────

# In-memory connection manager (use Redis pub/sub in production cluster)
_ws_connections: dict[str, list[WebSocket]] = {}


@router.websocket("/ws/{contract_id}")
async def contract_progress_ws(websocket: WebSocket, contract_id: str) -> None:
    """WebSocket endpoint for real-time contract processing progress.

    Clients connect with the contract ID and receive status updates
    as the pipeline progresses through each stage.
    """
    await websocket.accept()
    _ws_connections.setdefault(contract_id, []).append(websocket)
    logger.info("WebSocket connected for contract %s", contract_id)

    try:
        while True:
            # Keep connection alive; client can send pings
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        _ws_connections.get(contract_id, []).remove(websocket)
        logger.info("WebSocket disconnected for contract %s", contract_id)


async def broadcast_progress(update: ContractStatusUpdate) -> None:
    """Broadcast a processing status update to all connected WebSocket clients."""
    contract_key = str(update.contract_id)
    connections = _ws_connections.get(contract_key, [])
    dead: list[WebSocket] = []
    for ws in connections:
        try:
            await ws.send_json(update.model_dump(mode="json"))
        except Exception:
            dead.append(ws)
    for ws in dead:
        connections.remove(ws)
