"""Celery application configuration."""

from __future__ import annotations

from celery import Celery

from app.config import get_settings

settings = get_settings()

celery_app = Celery(
    "clauseguard",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)

celery_app.conf.update(
    # Serialisation
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    # Timezone
    timezone="UTC",
    enable_utc=True,
    # Task behaviour
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    # Result expiry
    result_expires=3600,
    # Task routes
    task_routes={
        "app.tasks.contract_tasks.parse_contract": {"queue": "parsing"},
        "app.tasks.contract_tasks.extract_clauses": {"queue": "ai"},
        "app.tasks.contract_tasks.classify_risks": {"queue": "ai"},
        "app.tasks.contract_tasks.embed_clauses": {"queue": "ai"},
        "app.tasks.contract_tasks.process_contract_pipeline": {"queue": "default"},
    },
    # Retry policy
    task_default_retry_delay=30,
    task_max_retries=3,
    # Rate limiting for AI tasks
    task_annotations={
        "app.tasks.contract_tasks.extract_clauses": {"rate_limit": "10/m"},
        "app.tasks.contract_tasks.classify_risks": {"rate_limit": "10/m"},
    },
)

# Auto-discover tasks
celery_app.autodiscover_tasks(["app.tasks"])
