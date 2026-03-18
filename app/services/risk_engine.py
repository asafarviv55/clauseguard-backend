"""Risk scoring engine with playbook support.

Playbooks define custom weights and thresholds per clause type, allowing
organisations to tailor the risk score to their specific risk appetite.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.models.contract import (
    Clause,
    ClauseType,
    Contract,
    RiskAssessment,
    RiskLevel,
)

logger = logging.getLogger(__name__)


@dataclass
class PlaybookRule:
    """A single rule in a risk playbook."""

    clause_type: ClauseType
    weight: float = 1.0
    critical_threshold: float = 80.0
    high_threshold: float = 60.0
    medium_threshold: float = 30.0
    required: bool = False
    missing_penalty: float = 20.0


@dataclass
class Playbook:
    """A risk assessment playbook defining per-clause-type rules."""

    id: str
    name: str
    description: str = ""
    rules: dict[ClauseType, PlaybookRule] = field(default_factory=dict)
    global_critical_threshold: float = 75.0
    global_high_threshold: float = 50.0
    global_medium_threshold: float = 25.0


# ── Built-in playbooks ────────────────────────────────────────────────────────

DEFAULT_PLAYBOOK = Playbook(
    id="default",
    name="Standard Risk Assessment",
    description="Balanced risk assessment suitable for most commercial contracts.",
    rules={
        ClauseType.INDEMNIFICATION: PlaybookRule(
            clause_type=ClauseType.INDEMNIFICATION, weight=1.5, required=True
        ),
        ClauseType.LIMITATION_OF_LIABILITY: PlaybookRule(
            clause_type=ClauseType.LIMITATION_OF_LIABILITY, weight=1.5, required=True
        ),
        ClauseType.TERMINATION: PlaybookRule(
            clause_type=ClauseType.TERMINATION, weight=1.2, required=True
        ),
        ClauseType.CONFIDENTIALITY: PlaybookRule(
            clause_type=ClauseType.CONFIDENTIALITY, weight=1.0, required=True
        ),
        ClauseType.DATA_PROTECTION: PlaybookRule(
            clause_type=ClauseType.DATA_PROTECTION, weight=1.3, required=True
        ),
        ClauseType.INTELLECTUAL_PROPERTY: PlaybookRule(
            clause_type=ClauseType.INTELLECTUAL_PROPERTY, weight=1.2
        ),
        ClauseType.NON_COMPETE: PlaybookRule(
            clause_type=ClauseType.NON_COMPETE, weight=1.1
        ),
        ClauseType.AUTO_RENEWAL: PlaybookRule(
            clause_type=ClauseType.AUTO_RENEWAL, weight=1.0
        ),
        ClauseType.GOVERNING_LAW: PlaybookRule(
            clause_type=ClauseType.GOVERNING_LAW, weight=0.8
        ),
        ClauseType.FORCE_MAJEURE: PlaybookRule(
            clause_type=ClauseType.FORCE_MAJEURE, weight=0.7
        ),
    },
)

AGGRESSIVE_PLAYBOOK = Playbook(
    id="aggressive",
    name="Aggressive Risk Assessment",
    description="Strict assessment for high-value or high-risk contracts.",
    global_critical_threshold=60.0,
    global_high_threshold=40.0,
    global_medium_threshold=20.0,
    rules={
        ClauseType.INDEMNIFICATION: PlaybookRule(
            clause_type=ClauseType.INDEMNIFICATION,
            weight=2.0,
            required=True,
            missing_penalty=30.0,
        ),
        ClauseType.LIMITATION_OF_LIABILITY: PlaybookRule(
            clause_type=ClauseType.LIMITATION_OF_LIABILITY,
            weight=2.0,
            required=True,
            missing_penalty=30.0,
        ),
        ClauseType.TERMINATION: PlaybookRule(
            clause_type=ClauseType.TERMINATION, weight=1.5, required=True
        ),
        ClauseType.DATA_PROTECTION: PlaybookRule(
            clause_type=ClauseType.DATA_PROTECTION,
            weight=1.8,
            required=True,
            missing_penalty=25.0,
        ),
        ClauseType.INSURANCE: PlaybookRule(
            clause_type=ClauseType.INSURANCE, weight=1.3, required=True
        ),
    },
)

PLAYBOOK_REGISTRY: dict[str, Playbook] = {
    "default": DEFAULT_PLAYBOOK,
    "aggressive": AGGRESSIVE_PLAYBOOK,
}


class RiskEngine:
    """Engine for calculating contract risk scores and assessments.

    Supports playbook-based customisation of risk weights and thresholds.
    """

    def __init__(self) -> None:
        self.playbooks = PLAYBOOK_REGISTRY

    def calculate_assessment(
        self,
        contract: Contract,
        clauses: list[Clause],
        playbook_id: str | None = None,
    ) -> RiskAssessment:
        """Calculate a comprehensive risk assessment for a contract.

        Args:
            contract: The contract being assessed.
            clauses: All extracted clauses for the contract.
            playbook_id: Optional playbook ID for custom scoring.

        Returns:
            A new RiskAssessment instance (not yet persisted).
        """
        playbook = self.playbooks.get(playbook_id or "default", DEFAULT_PLAYBOOK)
        logger.info("Using playbook '%s' for contract %s", playbook.id, contract.id)

        # Group clauses by type
        clauses_by_type: dict[ClauseType, list[Clause]] = {}
        for clause in clauses:
            clauses_by_type.setdefault(clause.clause_type, []).append(clause)

        # Calculate category scores
        category_scores: dict[str, dict[str, Any]] = {}
        weighted_scores: list[float] = []
        total_weight: float = 0.0

        for clause_type, rule in playbook.rules.items():
            type_clauses = clauses_by_type.get(clause_type, [])

            if not type_clauses and rule.required:
                # Penalise missing required clauses
                score = rule.missing_penalty
                category_scores[clause_type.value] = {
                    "score": score,
                    "level": self._score_to_level(score, playbook).value,
                    "clause_count": 0,
                    "missing_required": True,
                }
                weighted_scores.append(score * rule.weight)
                total_weight += rule.weight
                continue

            if type_clauses:
                # Use the highest risk score among clauses of this type
                max_score = max(c.risk_score for c in type_clauses)
                avg_score = sum(c.risk_score for c in type_clauses) / len(type_clauses)
                # Weighted combination: 70% max, 30% average
                effective_score = 0.7 * max_score + 0.3 * avg_score

                category_scores[clause_type.value] = {
                    "score": round(effective_score, 2),
                    "level": self._score_to_level(effective_score, playbook).value,
                    "clause_count": len(type_clauses),
                    "max_score": round(max_score, 2),
                    "avg_score": round(avg_score, 2),
                }
                weighted_scores.append(effective_score * rule.weight)
                total_weight += rule.weight

        # Handle unrecognised clause types not in playbook
        for clause_type, type_clauses in clauses_by_type.items():
            if clause_type not in playbook.rules:
                avg_score = sum(c.risk_score for c in type_clauses) / len(type_clauses)
                category_scores[clause_type.value] = {
                    "score": round(avg_score, 2),
                    "level": self._score_to_level(avg_score, playbook).value,
                    "clause_count": len(type_clauses),
                }
                weighted_scores.append(avg_score)
                total_weight += 1.0

        # Calculate overall score
        overall_score = (
            sum(weighted_scores) / total_weight if total_weight > 0 else 0.0
        )
        overall_score = round(min(100.0, max(0.0, overall_score)), 2)
        overall_level = self._score_to_level(overall_score, playbook)

        # Generate key findings and recommendations
        key_findings = self._generate_findings(clauses, category_scores, playbook)
        recommendations = self._generate_recommendations(
            clauses, category_scores, playbook
        )

        return RiskAssessment(
            contract_id=contract.id,
            overall_score=overall_score,
            overall_level=overall_level,
            category_scores=category_scores,
            key_findings=key_findings,
            recommendations=recommendations,
            playbook_id=playbook.id,
        )

    def _score_to_level(self, score: float, playbook: Playbook) -> RiskLevel:
        """Convert a numeric score to a risk level using playbook thresholds."""
        if score >= playbook.global_critical_threshold:
            return RiskLevel.CRITICAL
        if score >= playbook.global_high_threshold:
            return RiskLevel.HIGH
        if score >= playbook.global_medium_threshold:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW

    def _generate_findings(
        self,
        clauses: list[Clause],
        category_scores: dict[str, dict],
        playbook: Playbook,
    ) -> list[dict[str, str]]:
        """Generate key findings based on analysis results."""
        findings: list[dict[str, str]] = []

        # Flag critical and high risk clauses
        for clause in sorted(clauses, key=lambda c: c.risk_score, reverse=True)[:5]:
            if clause.risk_score >= playbook.global_high_threshold:
                findings.append({
                    "severity": clause.risk_level.value,
                    "clause_type": clause.clause_type.value,
                    "finding": clause.risk_explanation or f"High-risk {clause.clause_type.value} clause detected",
                    "section": clause.section_reference or "N/A",
                })

        # Flag missing required clauses
        for ct_value, scores in category_scores.items():
            if scores.get("missing_required"):
                findings.append({
                    "severity": "high",
                    "clause_type": ct_value,
                    "finding": f"Required {ct_value.replace('_', ' ')} clause is missing",
                    "section": "N/A",
                })

        return findings

    def _generate_recommendations(
        self,
        clauses: list[Clause],
        category_scores: dict[str, dict],
        playbook: Playbook,
    ) -> list[dict[str, str]]:
        """Generate actionable recommendations."""
        recommendations: list[dict[str, str]] = []

        # Recommendations for high-risk clauses with suggestions
        for clause in clauses:
            if clause.risk_score >= playbook.global_high_threshold and clause.suggested_revision:
                recommendations.append({
                    "priority": "high" if clause.risk_score >= playbook.global_critical_threshold else "medium",
                    "clause_type": clause.clause_type.value,
                    "recommendation": f"Revise {clause.clause_type.value.replace('_', ' ')} clause",
                    "suggested_text": clause.suggested_revision,
                })

        # Recommendations for missing required clauses
        for ct_value, scores in category_scores.items():
            if scores.get("missing_required"):
                recommendations.append({
                    "priority": "high",
                    "clause_type": ct_value,
                    "recommendation": f"Add a {ct_value.replace('_', ' ')} clause to the contract",
                    "suggested_text": None,
                })

        return recommendations
