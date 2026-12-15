# Expense Claim Checker (Track A: LLM / RAG)

Three-member modular system (`extract_claim() -> check_and_record_bill() -> decide_claim() -> save_decision_audit()`), using **MongoDB** for the Member 2 data & API layer.

## Why This Stack (Member 2)
- **MongoDB (`pymongo` + `mongomock`) over PostgreSQL/SQLite**: Fits nested, semi-structured LLM-extracted claims (`travel_dates`, `missing_fields`, optional kickoff fields like `pre_approved`) natively while still enforcing `$jsonSchema` constraints, partial unique duplicate-bill indexes, and 50k-row `IXSCAN` aggregations—plus `mongomock` enables instant offline CI testing. See [Data Model & MongoDB Design](docs/data_model.md#2-tool--technology-rationale).
- **FastAPI over Flask/Django**: Lean 3-endpoint service with automatic Pydantic contract validation and `/docs` OpenAPI generation without Django's ORM/UI overhead. See [API Specification](docs/api.md#why-fastapi-over-flask-or-django).

## Quick Start (Member 2 — MongoDB + FastAPI)
1. Copy env template (never commit `.env`):
   ```bash
   cp .env.example .env
   ```
2. Install pinned dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Start MongoDB (`docker compose up -d mongodb`) or set `USE_MOCK_DB=true` in `.env` for offline `mongomock`.
4. Run the FastAPI service:
   ```bash
   uvicorn src.api:app --reload --port 8000
   ```
5. Run tests:
   ```bash
   pytest -v tests/test_db_api.py
   ```
6. Run 50k-row index plan benchmark (against live MongoDB for `COLLSCAN` vs `IXSCAN` `executionStats`):
   ```bash
   python -m db.benchmark_plans --rows 50000
   ```

## 50k-Row MongoDB Query Plan Results (`python -m db.benchmark_plans --rows 50000`)
Measured on MongoDB 9.0.9 across 50,000 synthetic claims:
- `duplicate_bill_lookup`: `COLLSCAN` (50,000 docs, 146 ms) -> `IXSCAN` (1 doc, 15 ms)
- `daily_meal_aggregation`: `COLLSCAN` (50,000 docs, 83 ms) -> `IXSCAN` (12 docs, 8 ms)
- `employee_history_lookup`: `COLLSCAN` (50,000 docs, 116 ms) -> `IXSCAN` (100 docs, 0 ms)

## Documentation
- [Data Model & MongoDB Design](docs/data_model.md) (Member 2)
- [API Specification](docs/api.md) (Member 2)
- [Local Runbook](docs/runbook.md) (Member 2)

## Member Ownership
- **M1**: Policy authoring, synthetic dataset & split, Level 1 extraction (`src/extract.py`), baseline (`src/baseline.py`)
- **M2**: MongoDB schema/validators (`db/schema.py`, `db/init_mongo.js`), indexes (`db/indexes.py`), queries & contracts (`db/queries.py`), 50k query benchmark (`db/benchmark_plans.py`), FastAPI (`src/api.py`), tests (`tests/test_db_api.py`), docs
- **M3**: Policy RAG (`src/rag_policy.py`), Level 2 decision engine (`src/decide.py`), evaluation (`src/evaluate.py`), reports
