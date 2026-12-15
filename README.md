# Expense Claim Checker (Track A: LLM / RAG)

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.163-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![MongoDB](https://img.shields.io/badge/MongoDB-9.0-47A248?style=for-the-badge&logo=mongodb&logoColor=white)
![Groq](https://img.shields.io/badge/Groq-GPT--OSS--120B-F55036?style=for-the-badge)
![Pydantic](https://img.shields.io/badge/Pydantic-v2-E92063?style=for-the-badge&logo=pydantic&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![Pytest](https://img.shields.io/badge/Pytest-37%20Passed-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white)

> **Live Deployment (Render):** **[https://your-render-app.onrender.com](https://your-render-app.onrender.com)** *(replace with your live Render URL)*
> * **Workbench UI:** `/` · **Swagger API:** `/docs` · **Health:** `/health` · **Version (SHA + Model):** `/version`

### Team Contribution Split
| Member | Role & Ownership | Contribution |
| :--- | :--- | :---: |
| **Member 1 (M1)** | Policy authoring, synthetic dataset & split, Level 1 extraction (`extract.py`), baseline (`baseline.py`) | **33.3%** |
| **Member 2 (M2)** | MongoDB schema/validators, indexes, aggregation queries, 50k benchmark, FastAPI (`api.py`) & DB docs | **33.3%** |
| **Member 3 (M3)** | Policy RAG (`rag_policy.py`), Neuro-Symbolic + Groq decision engine (`decide.py`), eval (`evaluate.py`), UI & reports | **33.3%** |

An end-to-end, production-grade expense claim auditor (`extract_claim() -> check_and_record_bill() -> decide_claim() -> save_decision_audit()`) built with **FastAPI**, **MongoDB**, **Okapi BM25 Policy RAG**, and **Groq (`openai/gpt-oss-120b` / `20b` fallback)**, plus an interactive **Audit Workbench UI** at `/`.

---

## Architecture

```mermaid
flowchart TD
    subgraph Input["1. Ingestion & Extraction (M1)"]
        A["Raw Bill / Claim Form"] --> B["src/extract.py (Regex + LLM + Missing Fields)"]
    end

    subgraph DataLayer["2. MongoDB Data Layer (M2)"]
        B --> C["Unique Composite Index: (vendor, bill_number, bill_date, amount)"]
        C --> D["Aggregation Pipeline: Employee-Day Meal Total"]
    end

    subgraph DecisionEngine["3. Policy RAG & Neuro-Symbolic Decision (M3)"]
        D --> E["src/rag_policy.py (Okapi BM25 Numbered-Rule Retriever)"]
        E --> F["src/decide.py (Tier 1 Deterministic Guardrails)"]
        F -->|Semantic / Ambiguous| G["Groq LLM (openai/gpt-oss-120b -> 20b fallback)"]
        F -->|Deterministic Match| H["DecisionResult (approve / reject / needs_more_info)"]
        G --> H
    end

    subgraph Serving["4. Audit, Serving & UI (M2 + M3)"]
        H --> I["save_decision_audit() -> MongoDB claims + decision_audits"]
        H --> J["FastAPI (/evaluate, /health, /version) & Workbench UI (/)"]
    end
```

## Approach
1. **Level 1 Extraction (`src/extract.py`):** Parses raw bill text into a Pydantic `ExtractedClaim` (`vendor`, `bill_date`, `bill_number`, `amount`, `category`, `gst_number`, `missing_fields`) with regex fallback.
2. **Deterministic DB Checks (`db/queries.py`):** Enforces duplicate detection via a unique composite index `(vendor, bill_number, bill_date, amount)` and computes employee-day meal totals using a MongoDB aggregation pipeline (`$match` + `$group`).
3. **Policy RAG (`src/rag_policy.py`):** Chunks numbered policy rules (`policy/policy_v1.md` or dynamically uploaded `.md`/`.txt`/`.pdf` policies) and retrieves top-$k$ rules via zero-dependency **Okapi BM25**.
4. **Neuro-Symbolic Decision Engine (`src/decide.py`):** Applies deterministic SQL/schema guardrails first (duplicates, missing fields, GSTIN format, meal cap with `pre_approved` override, travel window, prohibited categories, cab vendors, line-item math, grade hotel caps), followed by constrained Groq LLM reasoning and deterministic fallback.

---

## Quick Start (Fresh Clone)

1. **Configure environment** (never commit `.env`):
   ```powershell
   cp .env.example .env
   # Add your GROQ_API_KEY inside .env (set USE_MOCK_DB=true if running without MongoDB)
   ```
2. **Install pinned dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```
3. **Start MongoDB & load 50,000-row history + indexes:**
   ```powershell
   docker compose up -d mongodb
   python -m db.benchmark_plans --rows 50000
   ```
4. **Run the API & Audit Workbench UI:**
   ```powershell
   uvicorn src.api:app --reload --port 8000
   ```
   * **Audit Workbench UI:** `http://127.0.0.1:8000/` (drag-and-drop datasets & policies, Decision Accuracy KPI, CSV export, MongoDB Essentials drawer)
   * **OpenAPI / Swagger Docs:** `http://127.0.0.1:8000/docs` (`GET /health`, `GET /version`, `POST /evaluate`)
5. **Run all automated tests & batch evaluation:**
   ```powershell
   python -m pytest -v
   python -m src.evaluate --input data/dev.json --policy policy/policy_v1.md --output data/dev_predictions.csv
   python -m src.evaluate --input data/sealed_test.json --policy policy/policy_v1.md --output data/predictions.csv
   ```

---

## Results
* **Automated Test Suite (`python -m pytest -v`):** **37 / 37 passed**
* **Full Synthetic Set (`data/all_claims.json`, 100 claims):** **99.0% Decision Accuracy (`99/100`)**
* **Dev Split (`data/dev.json`, 70 claims):** **94.29% Decision Accuracy (`66/70`)**

---

## Schema, Index Rationale & 50k Query Plans
* **Why MongoDB:** Expense bills arrive with semi-structured, vendor-varying fields and missing attributes; MongoDB `$jsonSchema` validation protects required types/enums while allowing flexible metadata and fast schema evolution (e.g., kickoff `pre_approved` field without table rewrites).
* **Measured on MongoDB 9.0.9 across 50,000 synthetic claims (`python -m db.benchmark_plans --rows 50000`):**
  * `duplicate_bill_lookup`: `COLLSCAN` (50,000 docs, 146 ms) $\rightarrow$ `IXSCAN` (1 doc, 15 ms)
  * `daily_meal_aggregation`: `COLLSCAN` (50,000 docs, 83 ms) $\rightarrow$ `IXSCAN` (12 docs, 8 ms)
  * `employee_history_lookup`: `COLLSCAN` (50,000 docs, 116 ms) $\rightarrow$ `IXSCAN` (100 docs, 0 ms)

---

## Known Limitations
* Evaluating `dev.json` standalone in batch mode cannot detect a duplicate if its original pair was placed in `sealed_test.json` (2 pairs in `dev.json`).
* Uploading `.pdf` policies via `/api/upload-policy` requires `pymupdf`; `.md` and `.txt` policies work natively.
* Rapid uncached batches on Groq's free tier may hit `429 Too Many Requests`, triggering automatic fallback to `openai/gpt-oss-20b` and deterministic rules.

---

## Documentation
* [System Architecture](docs/architecture.md)
* [Evaluation & Error Analysis Report](docs/eval_report.md)
* [Data Model & MongoDB Design](docs/data_model.md)
* [API Specification](docs/api.md) & [Local Runbook](docs/runbook.md)
* [Synthetic Data Spec](DATA.md) & [AI Usage Log](AI_USAGE.md)

---

## Team Ownership
* **M1 (Data, Extraction & Baseline):** `policy/policy_v1.md`, `data/generate_claims.py`, `data/generate_history.py`, `data/split_data.py`, `src/extract.py`, `src/baseline.py`, `tests/test_extract.py`, `DATA.md`.
* **M2 (MongoDB, Queries & FastAPI):** `docker-compose.yml`, `Dockerfile`, `.env.example`, `requirements.txt`, `db/schema.py`, `db/init_mongo.js`, `db/indexes.py`, `db/queries.py`, `db/benchmark_plans.py`, `src/api.py`, `tests/test_db_api.py`, `docs/data_model.md`, `docs/api.md`, `docs/runbook.md`.
* **M3 (Policy RAG, Decision Engine, UI & Eval):** `src/rag_policy.py`, `src/decide.py`, `src/evaluate.py`, `src/ui_server.py`, `static/index.html`, `data/predictions.csv`, `tests/test_decide_eval.py`, `docs/architecture.md`, `docs/eval_report.md`, `AI_USAGE.md`.
