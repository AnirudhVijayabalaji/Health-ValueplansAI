# FastAPI Specification (`src/api.py`) — Member 2

Interactive OpenAPI docs are served automatically by FastAPI at `/docs` (Swagger UI) and `/openapi.json`.

## Why FastAPI (over Flask or Django)
- **vs. Flask**: FastAPI enforces the frozen M1/M2/M3 Pydantic schemas (`ExtractedClaim`, `SqlCheckResult`, `DecisionResult`) directly on request/response payloads and auto-generates `/docs` and `/openapi.json` without manual Marshmallow/Swagger wiring.
- **vs. Django / DRF**: The service only exposes three lean API endpoints (`/health`, `/version`, `/evaluate`) with no UI or SQL ORM needed, so Django would add unnecessary boilerplate when persistence is handled directly by MongoDB (`pymongo`).

## Endpoints

### `GET /health`
Checks API availability and MongoDB connectivity.

**Response `200 OK`**:
```json
{
  "status": "ok",
  "db_backend": "mongodb",
  "db_name": "expense_claims",
  "db_connected": true,
  "latency_ms": 1.42
}
```
Returns `503 Service Unavailable` if the database ping fails.

---

### `GET /version`
Returns service version, Git commit SHA, configured LLM model, and DB backend.

**Response `200 OK`**:
```json
{
  "service": "expense-claim-checker",
  "version": "0.1.0",
  "git_sha": "ffcdb0d",
  "llm_model": "gpt-4o-mini",
  "db_backend": "mongodb"
}
```

---

### `POST /evaluate`
Runs the frozen orchestration pipeline:
`extract_claim() -> check_and_record_bill() -> decide_claim() -> save_decision_audit()`

**Request Body** (`EvaluateRequest`):
Provide either a structured `claim` (`ExtractedClaim`) or `raw_text` (when M1 `src/extract.py` is integrated):
```json
{
  "claim": {
    "claim_id": "CLM-101",
    "employee_id": "EMP-001",
    "grade": "L3",
    "trip_purpose": "Client workshop",
    "travel_dates": { "start": "2026-04-10", "end": "2026-04-12" },
    "vendor": "Cafe Coffee Day",
    "bill_date": "2026-04-10",
    "bill_number": "INV-9001",
    "amount": 450.0,
    "category": "meal",
    "gst_number": "29ABCDE1234F1Z5",
    "missing_fields": [],
    "raw_text": "Cafe Coffee Day Rs 450",
    "pre_approved": false
  }
}
```

**Response `200 OK`** (`EvaluateResponse`):
```json
{
  "claim_id": "CLM-101",
  "decision": "approve",
  "rule_number": "RULE-BASE-01",
  "reason": "Passed deterministic duplicate, completeness, and meal-cap checks.",
  "sql_check": {
    "is_duplicate": false,
    "duplicate_bill_id": null,
    "daily_meal_total": 450.0,
    "prior_claims_count": 0
  },
  "extracted_claim": { "...": "..." },
  "audit_recorded": true,
  "decider_mode": "m2_deterministic_fallback"
}
```
- When M3 `src/decide.py` (`decide_claim`) is present on `PYTHONPATH`, `/evaluate` automatically invokes it and reports `"decider_mode": "m3_decide"`.
- Returns `422` for invalid claim values (e.g., `amount <= 0` or invalid `category`) or missing both `claim` and `raw_text`.
- Returns `501` if `raw_text` is submitted before M1 `src/extract.py` is merged.
