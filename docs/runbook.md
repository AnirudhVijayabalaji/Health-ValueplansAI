# Local Runbook (`Member 2`)

## 1. Environment Setup
```bash
cp .env.example .env
python -m venv .venv
# Windows: .venv\Scripts\activate | macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```
> **Security rule**: Never commit `.env` or put real API keys in `.env.example`.

## 2. Start MongoDB

### Option A: Docker Compose (Recommended)
```bash
docker compose up -d mongodb
```
`db/init_mongo.js` automatically initializes the `employees`, `claims`, and `decision_audits` collections, `$jsonSchema` validators, and indexes on first boot.

To also run the FastAPI container:
```bash
docker compose --profile app up --build
```

### Option B: Offline / Mock Mode (No Docker or `mongod` installed)
Set `USE_MOCK_DB=true` in `.env` (uses `mongomock` in-memory).

## 3. Run the FastAPI Server
```bash
uvicorn src.api:app --reload --port 8000
```
- Health check: `GET http://localhost:8000/health`
- Version info: `GET http://localhost:8000/version`
- Swagger OpenAPI docs: `http://localhost:8000/docs`

## 4. Run 50,000-Row Query Plan Benchmark
Against a live MongoDB server (captures real `COLLSCAN` vs `IXSCAN` `executionStats`):
```bash
python -m db.benchmark_plans --rows 50000
```
Against in-memory `mongomock`:
```bash
python -m db.benchmark_plans --mock --rows 50000
```

## 5. Run Tests
```bash
pytest -v tests/test_db_api.py
```
