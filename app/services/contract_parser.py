"""PDF and DOCX parsing service.

Extracts raw text from uploaded contract documents, preserving section
structure where possible.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from pathlib import Path

import docx
import pdfplumber

logger = logging.getLogger(__name__)


@dataclass
class ParsedDocument:
    """Result of parsing a contract document."""

    text: str
    page_count: int
    pages: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


class ContractParser:
    """Extracts text content from PDF and DOCX contract files."""

    SUPPORTED_EXTENSIONS = {".pdf", ".docx"}

    def parse(self, file_path: str | Path) -> ParsedDocument:
        """Parse a document file and return extracted text.

        Args:
            file_path: Path to the PDF or DOCX file.

        Returns:
            ParsedDocument with full text, per-page text, and metadata.

        Raises:
            ValueError: If the file type is not supported.
            FileNotFoundError: If the file does not exist.
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        ext = path.suffix.lower()
        if ext not in self.SUPPORTED_EXTENSIONS:
            raise ValueError(f"Unsupported file extension: {ext}")

        if ext == ".pdf":
            return self._parse_pdf(path)
        return self._parse_docx(path)

    def parse_bytes(self, data: bytes, filename: str) -> ParsedDocument:
        """Parse document from bytes (useful for in-memory processing)."""
        ext = Path(filename).suffix.lower()
        if ext == ".pdf":
            return self._parse_pdf_bytes(data)
        elif ext == ".docx":
            return self._parse_docx_bytes(data)
        raise ValueError(f"Unsupported file extension: {ext}")

    def _parse_pdf(self, path: Path) -> ParsedDocument:
        """Extract text from a PDF file using pdfplumber."""
        pages: list[str] = []
        metadata: dict = {}

        with pdfplumber.open(path) as pdf:
            metadata = {
                "producer": pdf.metadata.get("Producer", ""),
                "creator": pdf.metadata.get("Creator", ""),
            }
            for page in pdf.pages:
                text = page.extract_text() or ""
                # Clean up common PDF artifacts
                text = self._clean_text(text)
                pages.append(text)

        full_text = "\n\n".join(pages)
        logger.info("Parsed PDF %s: %d pages, %d chars", path.name, len(pages), len(full_text))

        return ParsedDocument(
            text=full_text,
            page_count=len(pages),
            pages=pages,
            metadata=metadata,
        )

    def _parse_pdf_bytes(self, data: bytes) -> ParsedDocument:
        """Extract text from PDF bytes."""
        pages: list[str] = []
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                text = self._clean_text(page.extract_text() or "")
                pages.append(text)
        full_text = "\n\n".join(pages)
        return ParsedDocument(text=full_text, page_count=len(pages), pages=pages)

    def _parse_docx(self, path: Path) -> ParsedDocument:
        """Extract text from a DOCX file using python-docx."""
        doc = docx.Document(str(path))
        return self._extract_docx(doc)

    def _parse_docx_bytes(self, data: bytes) -> ParsedDocument:
        """Extract text from DOCX bytes."""
        doc = docx.Document(io.BytesIO(data))
        return self._extract_docx(doc)

    def _extract_docx(self, doc: docx.Document) -> ParsedDocument:
        """Extract structured text from a python-docx Document object."""
        paragraphs: list[str] = []
        metadata: dict = {
            "author": doc.core_properties.author or "",
            "title": doc.core_properties.title or "",
        }

        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue
            # Preserve heading structure
            if para.style and para.style.name and para.style.name.startswith("Heading"):
                level = para.style.name.replace("Heading", "").strip()
                text = f"{'#' * int(level if level.isdigit() else 1)} {text}"
            paragraphs.append(text)

        # Also extract text from tables
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    paragraphs.append(" | ".join(cells))

        full_text = "\n".join(paragraphs)
        # Approximate page count (250 words per page)
        word_count = len(full_text.split())
        page_count = max(1, word_count // 250)

        logger.info("Parsed DOCX: ~%d pages, %d chars", page_count, len(full_text))
        return ParsedDocument(
            text=full_text,
            page_count=page_count,
            pages=[full_text],
            metadata=metadata,
        )

    @staticmethod
    def _clean_text(text: str) -> str:
        """Clean common PDF extraction artifacts."""
        import re

        # Collapse multiple spaces
        text = re.sub(r" {2,}", " ", text)
        # Fix hyphenated line breaks
        text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
        # Normalise line endings
        text = re.sub(r"\r\n", "\n", text)
        return text.strip()
