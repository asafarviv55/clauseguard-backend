"""Async contract processing tasks (Celery).

Pipeline: upload -> parse -> extract -> classify -> embed -> notify
Each step updates the contract status so WebSocket clients receive progress.
"""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from celery import chain
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import async_session_factory
from app.models.contract import Clause, ClauseType, Contract, ContractStatus, RiskLevel
from app.services.ai_analyzer import AIAnalyzer
from app.services.contract_parser import ContractParser
from app.services.embedding_service import EmbeddingService
from app.services.risk_engine import RiskEngine
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


def _run_async(coro):
    """Run an async coroutine from a sync Celery task."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _update_status(
    contract_id: UUID,
    status: ContractStatus,
    **kwargs,
) -> None:
    """Update contract status in the database."""
    async with async_session_factory() as session:
        result = await session.execute(
            select(Contract).where(Contract.id == contract_id)
        )
        contract = result.scalar_one_or_none()
        if contract:
            contract.status = status
            for key, value in kwargs.items():
                if hasattr(contract, key):
                    setattr(contract, key, value)
            await session.commit()


@celery_app.task(bind=True, name="app.tasks.contract_tasks.parse_contract")
def parse_contract(self, contract_id: str) -> dict:
    """Step 1: Parse the uploaded document and extract raw text."""
    logger.info("Parsing contract %s", contract_id)
    cid = UUID(contract_id)

    async def _parse():
        _run_async_inner = None
        async with async_session_factory() as session:
            result = await session.execute(
                select(Contract).where(Contract.id == cid)
            )
            contract = result.scalar_one()
            contract.status = ContractStatus.PARSING
            await session.commit()

            parser = ContractParser()
            try:
                parsed = parser.parse(contract.file_path)
            except Exception as exc:
                contract.status = ContractStatus.FAILED
                contract.error_message = str(exc)
                await session.commit()
                raise

            contract.raw_text = parsed.text
            contract.page_count = parsed.page_count
            contract.metadata_json = parsed.metadata
            await session.commit()

            return {
                "contract_id": contract_id,
                "text_length": len(parsed.text),
                "page_count": parsed.page_count,
            }

    return _run_async(_parse())


@celery_app.task(bind=True, name="app.tasks.contract_tasks.extract_clauses")
def extract_clauses(self, parse_result: dict) -> dict:
    """Step 2: Use AI to extract clauses from the parsed text."""
    contract_id = parse_result["contract_id"]
    cid = UUID(contract_id)
    logger.info("Extracting clauses for contract %s", contract_id)

    async def _extract():
        async with async_session_factory() as session:
            result = await session.execute(
                select(Contract).where(Contract.id == cid)
            )
            contract = result.scalar_one()
            contract.status = ContractStatus.EXTRACTING
            await session.commit()

            if not contract.raw_text:
                contract.status = ContractStatus.FAILED
                contract.error_message = "No text extracted from document"
                await session.commit()
                raise ValueError("No text to analyse")

            analyzer = AIAnalyzer()
            raw_clauses = await analyzer.extract_clauses(contract.raw_text)

            # Generate summary
            summary = await analyzer.summarize_contract(contract.raw_text)
            contract.summary = summary

            # Persist clauses
            clause_ids = []
            for rc in raw_clauses:
                clause = Clause(
                    contract_id=cid,
                    clause_type=ClauseType(rc["clause_type"]),
                    title=rc.get("title", "Untitled"),
                    text=rc["text"],
                    section_reference=rc.get("section_reference"),
                    page_number=rc.get("page_number"),
                    risk_level=RiskLevel(rc.get("risk_level", "medium")),
                    risk_score=rc.get("risk_score", 50.0),
                    risk_explanation=rc.get("risk_explanation"),
                    suggested_revision=rc.get("suggested_revision"),
                )
                session.add(clause)
                await session.flush()
                clause_ids.append(str(clause.id))

            await session.commit()

            return {
                "contract_id": contract_id,
                "clause_count": len(clause_ids),
                "clause_ids": clause_ids,
            }

    return _run_async(_extract())


@celery_app.task(bind=True, name="app.tasks.contract_tasks.classify_risks")
def classify_risks(self, extract_result: dict) -> dict:
    """Step 3: Calculate aggregate risk assessment."""
    contract_id = extract_result["contract_id"]
    cid = UUID(contract_id)
    logger.info("Classifying risks for contract %s", contract_id)

    async def _classify():
        async with async_session_factory() as session:
            result = await session.execute(
                select(Contract).where(Contract.id == cid)
            )
            contract = result.scalar_one()
            contract.status = ContractStatus.CLASSIFYING
            await session.commit()

            # Reload with clauses
            await session.refresh(contract, ["clauses"])

            engine = RiskEngine()
            assessment = engine.calculate_assessment(
                contract=contract,
                clauses=contract.clauses,
            )
            session.add(assessment)

            contract.overall_risk_score = assessment.overall_score
            contract.overall_risk_level = assessment.overall_level
            await session.commit()

            return {
                "contract_id": contract_id,
                "overall_score": assessment.overall_score,
                "overall_level": assessment.overall_level.value,
                "clause_ids": extract_result.get("clause_ids", []),
            }

    return _run_async(_classify())


@celery_app.task(bind=True, name="app.tasks.contract_tasks.embed_clauses")
def embed_clauses_task(self, classify_result: dict) -> dict:
    """Step 4: Generate and store embeddings for all clauses."""
    contract_id = classify_result["contract_id"]
    cid = UUID(contract_id)
    logger.info("Embedding clauses for contract %s", contract_id)

    settings = get_settings()
    if not settings.enable_embedding_search:
        logger.info("Embedding disabled, skipping")
        return {**classify_result, "embedded": 0}

    async def _embed():
        async with async_session_factory() as session:
            result = await session.execute(
                select(Contract).where(Contract.id == cid)
            )
            contract = result.scalar_one()
            contract.status = ContractStatus.EMBEDDING
            await session.commit()

            await session.refresh(contract, ["clauses"])

            service = EmbeddingService()
            embedded = await service.embed_clauses(session, contract.clauses)

            contract.status = ContractStatus.COMPLETED
            await session.commit()

            return {
                "contract_id": contract_id,
                "embedded": embedded,
                "overall_score": classify_result.get("overall_score"),
                "overall_level": classify_result.get("overall_level"),
            }

    return _run_async(_embed())


@celery_app.task(bind=True, name="app.tasks.contract_tasks.process_contract_pipeline")
def process_contract_pipeline(self, contract_id: str) -> None:
    """Orchestrate the full contract processing pipeline as a Celery chain.

    Pipeline: parse -> extract -> classify -> embed
    Each task passes its result to the next.
    """
    logger.info("Starting pipeline for contract %s", contract_id)
    pipeline = chain(
        parse_contract.s(contract_id),
        extract_clauses.s(),
        classify_risks.s(),
        embed_clauses_task.s(),
    )
    pipeline.apply_async()
