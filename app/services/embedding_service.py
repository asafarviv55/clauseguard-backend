"""pgvector embedding storage and semantic search service."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from openai import AsyncOpenAI
from pgvector.sqlalchemy import Vector
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.contract import Clause, ClauseType, Contract

logger = logging.getLogger(__name__)

EMBEDDING_DIMENSION = 1536


class EmbeddingService:
    """Service for generating, storing, and searching clause embeddings.

    Uses OpenAI's text-embedding model for vectorisation and PostgreSQL
    pgvector for cosine similarity search.
    """

    def __init__(self) -> None:
        settings = get_settings()
        self.client = AsyncOpenAI(api_key=settings.openai_api_key.get_secret_value())
        self.model = settings.openai_embedding_model

    async def generate_embedding(self, text: str) -> list[float]:
        """Generate an embedding vector for the given text.

        Args:
            text: The text to embed.

        Returns:
            A list of floats representing the embedding vector.
        """
        # Truncate to model's max input (8191 tokens ~ 32000 chars)
        truncated = text[:32000]
        try:
            response = await self.client.embeddings.create(
                model=self.model,
                input=truncated,
            )
            return response.data[0].embedding
        except Exception:
            logger.exception("Failed to generate embedding")
            raise

    async def generate_embeddings_batch(
        self, texts: list[str], batch_size: int = 100
    ) -> list[list[float]]:
        """Generate embeddings for multiple texts in batches.

        Args:
            texts: List of texts to embed.
            batch_size: Number of texts per API call.

        Returns:
            List of embedding vectors in the same order as input.
        """
        all_embeddings: list[list[float]] = []

        for i in range(0, len(texts), batch_size):
            batch = [t[:32000] for t in texts[i : i + batch_size]]
            try:
                response = await self.client.embeddings.create(
                    model=self.model,
                    input=batch,
                )
                batch_embeddings = [item.embedding for item in response.data]
                all_embeddings.extend(batch_embeddings)
            except Exception:
                logger.exception("Batch embedding failed at index %d", i)
                # Fill with None-length vectors so indices stay aligned
                all_embeddings.extend([[0.0] * EMBEDDING_DIMENSION] * len(batch))

        return all_embeddings

    async def embed_clauses(
        self, db: AsyncSession, clauses: list[Clause]
    ) -> int:
        """Generate and store embeddings for a list of clauses.

        Args:
            db: Database session.
            clauses: Clauses to embed.

        Returns:
            Number of clauses successfully embedded.
        """
        texts = [f"{c.title}: {c.text}" for c in clauses]
        embeddings = await self.generate_embeddings_batch(texts)

        embedded_count = 0
        for clause, embedding in zip(clauses, embeddings, strict=True):
            if any(v != 0.0 for v in embedding):
                clause.embedding = embedding
                embedded_count += 1

        logger.info("Embedded %d/%d clauses", embedded_count, len(clauses))
        return embedded_count

    async def find_similar(
        self,
        db: AsyncSession,
        text: str,
        user_id: uuid.UUID,
        clause_type: ClauseType | None = None,
        limit: int = 10,
    ) -> list[Clause]:
        """Find semantically similar clauses using cosine distance.

        Args:
            db: Database session.
            text: Query text to find similar clauses for.
            user_id: Restrict results to this user's contracts.
            clause_type: Optional filter by clause type.
            limit: Maximum number of results.

        Returns:
            List of similar Clause objects ordered by similarity.
        """
        query_embedding = await self.generate_embedding(text)

        # Build the similarity query using pgvector's cosine distance operator
        stmt = (
            select(Clause)
            .join(Contract, Clause.contract_id == Contract.id)
            .where(
                Contract.owner_id == user_id,
                Clause.embedding.is_not(None),
            )
            .order_by(Clause.embedding.cosine_distance(query_embedding))
            .limit(limit)
        )

        if clause_type:
            stmt = stmt.where(Clause.clause_type == clause_type)

        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def find_similar_across_all(
        self,
        db: AsyncSession,
        text: str,
        limit: int = 10,
        min_similarity: float = 0.7,
    ) -> list[dict[str, Any]]:
        """Find similar clauses across all contracts (admin use).

        Returns clause data with similarity scores.
        """
        query_embedding = await self.generate_embedding(text)
        embedding_str = "[" + ",".join(str(v) for v in query_embedding) + "]"

        # Raw SQL for similarity score computation
        raw_query = text(
            """
            SELECT
                c.id,
                c.clause_type,
                c.title,
                c.text,
                c.risk_level,
                c.risk_score,
                1 - (c.embedding <=> :embedding::vector) AS similarity
            FROM clauses c
            WHERE c.embedding IS NOT NULL
            ORDER BY c.embedding <=> :embedding::vector
            LIMIT :limit
            """
        )
        result = await db.execute(
            raw_query,
            {"embedding": embedding_str, "limit": limit},
        )
        rows = result.fetchall()
        return [
            {
                "id": str(row.id),
                "clause_type": row.clause_type,
                "title": row.title,
                "text": row.text,
                "risk_level": row.risk_level,
                "risk_score": row.risk_score,
                "similarity": round(row.similarity, 4),
            }
            for row in rows
            if row.similarity >= min_similarity
        ]
