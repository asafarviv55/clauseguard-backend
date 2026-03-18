"""API v1 router aggregator."""

from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.clauses import router as clauses_router
from app.api.v1.contracts import router as contracts_router
from app.api.v1.risk import router as risk_router

api_v1_router = APIRouter(prefix="/api/v1")

api_v1_router.include_router(auth_router)
api_v1_router.include_router(contracts_router)
api_v1_router.include_router(clauses_router)
api_v1_router.include_router(risk_router)
