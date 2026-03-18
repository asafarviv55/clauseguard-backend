"""Tests for contract endpoints and parsing."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.contract import Contract, ContractStatus
from app.models.user import User
from app.services.contract_parser import ContractParser, ParsedDocument


class TestContractParser:
    """Tests for the ContractParser service."""

    def test_clean_text_collapses_spaces(self):
        parser = ContractParser()
        result = parser._clean_text("hello    world")
        assert result == "hello world"

    def test_clean_text_fixes_hyphenation(self):
        parser = ContractParser()
        result = parser._clean_text("con-\ntract")
        assert result == "contract"

    def test_clean_text_normalises_line_endings(self):
        parser = ContractParser()
        result = parser._clean_text("line1\r\nline2")
        assert result == "line1\nline2"

    def test_parse_nonexistent_file_raises(self):
        parser = ContractParser()
        with pytest.raises(FileNotFoundError):
            parser.parse("/nonexistent/file.pdf")

    def test_parse_unsupported_extension_raises(self):
        parser = ContractParser()
        with pytest.raises(ValueError, match="Unsupported"):
            parser.parse_bytes(b"data", "file.txt")

    def test_supported_extensions(self):
        assert ".pdf" in ContractParser.SUPPORTED_EXTENSIONS
        assert ".docx" in ContractParser.SUPPORTED_EXTENSIONS


class TestContractEndpoints:
    """Tests for contract API endpoints."""

    @pytest.mark.asyncio
    async def test_health_check(self, client):
        response = await client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"

    @pytest.mark.asyncio
    async def test_list_contracts_unauthenticated(self, client):
        response = await client.get("/api/v1/contracts/")
        assert response.status_code == 422  # Missing Authorization header

    @pytest.mark.asyncio
    async def test_upload_unsupported_file_type(self, client, auth_token):
        response = await client.post(
            "/api/v1/contracts/upload",
            headers={"Authorization": f"Bearer {auth_token}"},
            data={"title": "Test Contract", "language": "en"},
            files={"file": ("test.txt", b"hello world", "text/plain")},
        )
        assert response.status_code == 415

    @pytest.mark.asyncio
    async def test_get_nonexistent_contract(self, client, auth_token):
        fake_id = uuid.uuid4()
        response = await client.get(
            f"/api/v1/contracts/{fake_id}",
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        assert response.status_code == 404


class TestContractModel:
    """Tests for the Contract ORM model."""

    @pytest.mark.asyncio
    async def test_create_contract(self, db_session: AsyncSession, test_user: User):
        contract = Contract(
            owner_id=test_user.id,
            title="NDA Agreement",
            filename="nda.pdf",
            file_path="/uploads/nda.pdf",
            file_size_bytes=1024,
            mime_type="application/pdf",
            status=ContractStatus.UPLOADED,
        )
        db_session.add(contract)
        await db_session.flush()
        await db_session.refresh(contract)

        assert contract.id is not None
        assert contract.status == ContractStatus.UPLOADED
        assert contract.owner_id == test_user.id
        assert contract.title == "NDA Agreement"

    @pytest.mark.asyncio
    async def test_contract_status_transitions(self, db_session: AsyncSession, test_user: User):
        contract = Contract(
            owner_id=test_user.id,
            title="SaaS Agreement",
            filename="saas.pdf",
            file_path="/uploads/saas.pdf",
            file_size_bytes=2048,
            mime_type="application/pdf",
        )
        db_session.add(contract)
        await db_session.flush()

        # Simulate pipeline status transitions
        for status in [
            ContractStatus.PARSING,
            ContractStatus.EXTRACTING,
            ContractStatus.CLASSIFYING,
            ContractStatus.EMBEDDING,
            ContractStatus.COMPLETED,
        ]:
            contract.status = status
            await db_session.flush()
            assert contract.status == status
