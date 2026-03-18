"""OpenAI-based clause extraction and risk classification service."""

from __future__ import annotations

import json
import logging
from typing import Any

from openai import AsyncOpenAI

from app.config import get_settings
from app.models.contract import ClauseType, RiskLevel

logger = logging.getLogger(__name__)

# System prompt for clause extraction
CLAUSE_EXTRACTION_PROMPT = """\
You are a legal AI assistant specialising in contract risk analysis.
Given the text of a contract, extract all significant clauses.

For each clause, return a JSON object with:
- "clause_type": one of {clause_types}
- "title": a short descriptive title
- "text": the exact clause text from the contract
- "section_reference": the section number/heading if identifiable, else null
- "page_number": estimated page number if identifiable, else null
- "risk_level": one of ["low", "medium", "high", "critical"]
- "risk_score": a float from 0.0 to 100.0
- "risk_explanation": why this risk level was assigned
- "suggested_revision": a suggested revision to reduce risk, or null if low risk

Return a JSON array of clause objects. Only valid JSON, no markdown.
Focus on clauses that have legal or commercial risk implications.
"""

RISK_CLASSIFICATION_PROMPT = """\
You are a contract risk expert. Analyse the following clause and classify its risk.

Clause type: {clause_type}
Clause text:
{clause_text}

Consider these risk factors:
1. One-sided or unfair terms
2. Unlimited liability exposure
3. Overly broad indemnification
4. Unreasonable termination conditions
5. Missing standard protections
6. Auto-renewal traps
7. Restrictive non-compete scope
8. Weak data protection provisions
9. Unfavorable governing law or venue
10. Missing limitation of liability caps

Return a JSON object with:
- "risk_level": one of ["low", "medium", "high", "critical"]
- "risk_score": float 0.0-100.0
- "risk_explanation": detailed explanation
- "suggested_revision": improved clause text, or null
- "key_concerns": list of specific concern strings

Only valid JSON, no markdown.
"""

CONTRACT_SUMMARY_PROMPT = """\
You are a legal analyst. Provide a concise executive summary of this contract.
Include: parties involved, subject matter, key dates, value/compensation,
governing law, and the top 3 risk areas.
Keep it under 300 words.
"""


class AIAnalyzer:
    """Service for AI-powered contract analysis using OpenAI."""

    def __init__(self) -> None:
        settings = get_settings()
        self.client = AsyncOpenAI(api_key=settings.openai_api_key.get_secret_value())
        self.model = settings.openai_model
        self.max_tokens = settings.openai_max_tokens
        self.temperature = settings.openai_temperature

    async def extract_clauses(self, contract_text: str) -> list[dict[str, Any]]:
        """Extract and classify all significant clauses from contract text.

        Args:
            contract_text: Full text of the contract.

        Returns:
            List of clause dictionaries with type, risk, and suggestions.
        """
        clause_types = ", ".join(f'"{ct.value}"' for ct in ClauseType)
        system_prompt = CLAUSE_EXTRACTION_PROMPT.format(clause_types=clause_types)

        # Split long contracts into chunks to stay within context limits
        chunks = self._split_text(contract_text, max_chars=12000)
        all_clauses: list[dict[str, Any]] = []

        for i, chunk in enumerate(chunks):
            logger.info("Extracting clauses from chunk %d/%d", i + 1, len(chunks))
            try:
                response = await self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {
                            "role": "user",
                            "content": f"Extract clauses from this contract section:\n\n{chunk}",
                        },
                    ],
                    max_tokens=self.max_tokens,
                    temperature=self.temperature,
                    response_format={"type": "json_object"},
                )
                content = response.choices[0].message.content or "[]"
                parsed = json.loads(content)

                # Handle both {"clauses": [...]} and [...] formats
                if isinstance(parsed, dict) and "clauses" in parsed:
                    clauses = parsed["clauses"]
                elif isinstance(parsed, list):
                    clauses = parsed
                else:
                    clauses = [parsed]

                all_clauses.extend(clauses)
            except json.JSONDecodeError:
                logger.error("Failed to parse AI response as JSON for chunk %d", i + 1)
            except Exception:
                logger.exception("AI extraction failed for chunk %d", i + 1)

        logger.info("Extracted %d clauses total", len(all_clauses))
        return self._validate_clauses(all_clauses)

    async def classify_clause(self, clause_type: str, clause_text: str) -> dict[str, Any]:
        """Classify risk for a single clause.

        Args:
            clause_type: The type of clause.
            clause_text: The clause text to analyse.

        Returns:
            Dictionary with risk_level, risk_score, explanation, and suggestion.
        """
        prompt = RISK_CLASSIFICATION_PROMPT.format(
            clause_type=clause_type,
            clause_text=clause_text,
        )
        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": "You are a contract risk classification expert."},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=1024,
                temperature=self.temperature,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content or "{}"
            return json.loads(content)
        except Exception:
            logger.exception("Clause classification failed")
            return {
                "risk_level": "medium",
                "risk_score": 50.0,
                "risk_explanation": "Classification unavailable - manual review recommended",
                "suggested_revision": None,
            }

    async def summarize_contract(self, contract_text: str) -> str:
        """Generate an executive summary of a contract.

        Args:
            contract_text: Full or truncated contract text.

        Returns:
            Summary string.
        """
        # Truncate to fit context window
        truncated = contract_text[:8000] if len(contract_text) > 8000 else contract_text

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": CONTRACT_SUMMARY_PROMPT},
                    {"role": "user", "content": truncated},
                ],
                max_tokens=1024,
                temperature=0.3,
            )
            return response.choices[0].message.content or "Summary unavailable."
        except Exception:
            logger.exception("Contract summarisation failed")
            return "Summary generation failed. Please review the contract manually."

    def _split_text(self, text: str, max_chars: int = 12000) -> list[str]:
        """Split text into chunks, preferring paragraph boundaries."""
        if len(text) <= max_chars:
            return [text]

        chunks: list[str] = []
        paragraphs = text.split("\n\n")
        current_chunk: list[str] = []
        current_len = 0

        for para in paragraphs:
            if current_len + len(para) > max_chars and current_chunk:
                chunks.append("\n\n".join(current_chunk))
                current_chunk = []
                current_len = 0
            current_chunk.append(para)
            current_len += len(para)

        if current_chunk:
            chunks.append("\n\n".join(current_chunk))

        return chunks

    @staticmethod
    def _validate_clauses(raw_clauses: list[dict]) -> list[dict[str, Any]]:
        """Validate and normalise extracted clause data."""
        valid_types = {ct.value for ct in ClauseType}
        valid_levels = {rl.value for rl in RiskLevel}
        validated: list[dict[str, Any]] = []

        for clause in raw_clauses:
            if not isinstance(clause, dict):
                continue
            if not clause.get("text"):
                continue

            # Normalise clause_type
            ct = clause.get("clause_type", "other")
            if ct not in valid_types:
                ct = "other"
            clause["clause_type"] = ct

            # Normalise risk_level
            rl = clause.get("risk_level", "medium")
            if rl not in valid_levels:
                rl = "medium"
            clause["risk_level"] = rl

            # Normalise risk_score
            try:
                score = float(clause.get("risk_score", 50.0))
                clause["risk_score"] = max(0.0, min(100.0, score))
            except (TypeError, ValueError):
                clause["risk_score"] = 50.0

            # Ensure title exists
            if not clause.get("title"):
                clause["title"] = f"{ct.replace('_', ' ').title()} Clause"

            validated.append(clause)

        return validated
