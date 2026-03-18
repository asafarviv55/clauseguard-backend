# ClauseGuard - AI Contract Risk Analyzer

Production-grade FastAPI backend for AI-powered contract risk analysis. Upload contracts (PDF/DOCX), automatically extract clauses, classify risks using OpenAI, and search similar clause language with vector embeddings.

## Architecture

```
                                    ClauseGuard Backend
 ┌─────────────────────────────────────────────────────────────────────────┐
 │                                                                         │
 │  ┌──────────┐    ┌──────────────┐    ┌──────────────────────────────┐   │
 │  │  Client   │───▶│  FastAPI     │───▶│  PostgreSQL + pgvector      │   │
 │  │  (REST /  │    │  API Server  │    │  ┌────────┐  ┌───────────┐  │   │
 │  │  WebSocket│◀───│              │    │  │ Tables  │  │ Vectors   │  │   │
 │  └──────────┘    └──────┬───────┘    │  └────────┘  └───────────┘  │   │
 │                         │            └──────────────────────────────┘   │
 │                         │ dispatch                                      │
 │                         ▼                                               │
 │               ┌──────────────────┐                                      │
 │               │  Redis           │                                      │
 │               │  (Broker + Cache)│                                      │
 │               └────────┬─────────┘                                      │
 │                        │                                                │
 │                        ▼                                                │
 │        ┌───────────────────────────────────┐                            │
 │        │         Celery Workers            │                            │
 │        │                                   │                            │
 │        │  ┌─────────┐  ┌──────────────┐    │     ┌──────────────┐      │
 │        │  │ Parse   │─▶│ Extract      │────│────▶│  OpenAI API  │      │
 │        │  │ (PDF/   │  │ Clauses (AI) │    │     └──────────────┘      │
 │        │  │  DOCX)  │  └──────┬───────┘    │                            │
 │        │  └─────────┘         │            │                            │
 │        │              ┌───────▼────────┐   │                            │
 │        │              │ Classify Risks │   │                            │
 │        │              └───────┬────────┘   │                            │
 │        │              ┌───────▼────────┐   │                            │
 │        │              │ Embed Clauses  │   │                            │
 │        │              │ (pgvector)     │   │                            │
 │        │              └────────────────┘   │                            │
 │        └───────────────────────────────────┘                            │
 └─────────────────────────────────────────────────────────────────────────┘
```

### Processing Pipeline

```
Upload ──▶ Parse ──▶ Extract Clauses ──▶ Classify Risks ──▶ Embed ──▶ Done
  │          │            │                   │               │         │
  └──────────┴────────────┴───────────────────┴───────────────┴─────────┘
                        WebSocket progress updates
```

## Tech Stack

| Component | Technology |
|-----------|-----------|
| API Framework | FastAPI (async) |
| Database | PostgreSQL 16 + pgvector |
| ORM | SQLAlchemy 2.0 (async) |
| Migrations | Alembic |
| Task Queue | Celery + Redis |
| AI | OpenAI GPT-4o + text-embedding-3-small |
| Auth | JWT (python-jose + bcrypt) |
| Doc Parsing | pdfplumber + python-docx |
| Validation | Pydantic v2 (strict mode) |
| Containerisation | Docker (multi-stage) |
| CI | GitHub Actions (pytest + ruff) |

## Quick Start

### Prerequisites

- Python 3.11+
- Docker & Docker Compose
- OpenAI API key

### 1. Clone and configure

```bash
git clone https://github.com/asafarviv55/clauseguard-backend.git
cd clauseguard-backend
cp .env.example .env
# Edit .env and set your OPENAI_API_KEY
```

### 2. Start with Docker Compose

```bash
docker compose up -d
```

This starts the API server, Celery worker, PostgreSQL (with pgvector), and Redis.

### 3. Run migrations

```bash
docker compose exec api alembic upgrade head
```

### 4. Access the API

- **Swagger UI**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc
- **Health check**: http://localhost:8000/health

### Local Development (without Docker)

```bash
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r requirements-dev.txt

# Start PostgreSQL and Redis separately, then:
uvicorn app.main:app --reload --port 8000

# In another terminal, start the Celery worker:
celery -A app.tasks.celery_app worker --loglevel=info
```

## API Endpoints

### Authentication
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/auth/register` | Register new user |
| POST | `/api/v1/auth/login` | Login, get JWT tokens |
| POST | `/api/v1/auth/refresh` | Refresh access token |
| GET | `/api/v1/auth/me` | Get current user profile |

### Contracts
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/contracts/upload` | Upload contract (PDF/DOCX) |
| GET | `/api/v1/contracts/` | List user's contracts |
| GET | `/api/v1/contracts/{id}` | Get contract with clauses |
| DELETE | `/api/v1/contracts/{id}` | Delete contract |
| POST | `/api/v1/contracts/{id}/reanalyze` | Re-run analysis |
| GET | `/api/v1/contracts/stats` | User contract statistics |
| WS | `/api/v1/contracts/ws/{id}` | Real-time progress |

### Clauses
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/clauses/` | List clauses (filter by type, risk) |
| GET | `/api/v1/clauses/{id}` | Get clause detail |
| PATCH | `/api/v1/clauses/{id}` | Update clause (flag, revise) |
| POST | `/api/v1/clauses/similar` | Semantic similarity search |

### Risk
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/risk/assessment/{id}` | Get risk assessment |
| GET | `/api/v1/risk/assessments` | List all assessments |
| POST | `/api/v1/risk/recalculate/{id}` | Recalculate with playbook |
| GET | `/api/v1/risk/summary` | Aggregate risk summary |

## Design Patterns

- **CQRS**: Separate write models (Contract, Clause) and read projections (ContractListOut, RiskAssessmentOut)
- **Event-driven pipeline**: Upload triggers a Celery task chain (parse -> extract -> classify -> embed)
- **Playbook-based risk scoring**: Configurable risk weights and thresholds per clause type
- **Repository pattern**: Database access through async session dependency injection

## Testing

```bash
pytest tests/ -v --cov=app --cov-report=term-missing
```

## License

MIT
