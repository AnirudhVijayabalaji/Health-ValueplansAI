# System Architecture — Expense Claim Checker (Track A)

## Overview
The system automates corporate expense claim auditing using a **4-tier Neuro-Symbolic + RAG + MongoDB** pipeline (`extract_claim() -> check_and_record_bill() -> decide_claim() -> save_decision_audit()`).

```mermaid
flowchart TD
    A["Raw Bill / Claim Form"] --> B["M1: src/extract.py (Regex + LLM + Missing-Field Detection)"]
    B --> C["M2: db/queries.py (Unique Composite Index + Daily Meal Aggregation)"]
    C --> D["M3: src/rag_policy.py (Okapi BM25 Numbered-Rule Retriever)"]
    D --> E["M3: src/decide.py (Tier 1 Deterministic Guardrails)"]
    E -->|Semantic / Ambiguous| F["Groq LLM (openai/gpt-oss-120b -> 20b fallback)"]
    E -->|Deterministic Match| G["DecisionResult (approve / reject / needs_more_info)"]
    F --> G
    G --> H["M2: save_decision_audit() -> MongoDB claims + decision_audits"]
    G --> I["FastAPI (/evaluate, /health, /version) & Workbench UI (/)"]
```

## Component Responsibilities
1. **Level 1 Extraction (`src/extract.py`, M1):** Extracts `vendor`, `bill_date`, `bill_number`, `amount`, `category`, `gst_number`, and `missing_fields` into `ExtractedClaim` (Pydantic v2), with regex fallback.
2. **Database & Deterministic Aggregation (`db/schema.py`, `db/indexes.py`, `db/queries.py`, M2):**
   * Enforces `$jsonSchema` constraints on `claims` and `decision_audits`.
   * Blocks duplicate bills via a unique composite index on `(vendor, bill_number, bill_date, amount)`.
   * Computes per-employee daily meal totals in MongoDB using an aggregation pipeline (`$match` + `$group`).
3. **Policy RAG (`src/rag_policy.py`, M3):**
   * Parses `policy/policy_v1.md` (and any dynamically uploaded `.md`/`.txt`/`.pdf` policy via `/api/upload-policy`) into numbered `PolicyRule` chunks (`Rule 1`..`Rule 7` / `R1`..`R10`).
   * Uses a zero-dependency **Okapi BM25** (`k1=1.5, b=0.75`) retriever so exact rule numbers, ₹ limits, and keywords are retrieved deterministically.
4. **Hybrid Decision Engine (`src/decide.py`, M3):**
   * **Tier 1 (Deterministic Guardrails):** Enforces duplicate rejection, missing-field `needs_more_info`, GSTIN format checks, daily meal caps (`pre_approved` override supported), travel date windows, prohibited keywords (word-boundary regex), unapproved cab vendors, line-item math consistency, and grade-based hotel caps.
   * **Tier 2 (Constrained Groq LLM + Fallback):** Sends retrieved rules + weekday/weekend context to Groq (`openai/gpt-oss-120b` with `max_retries=0, timeout=15s` and automatic fallback to `openai/gpt-oss-20b` and deterministic rules on `429`/offline).
5. **Serving & UI (`src/api.py`, `src/ui_server.py`, `static/index.html`):**
   * Exposes `/evaluate`, `/health`, `/version`, OpenAPI `/docs`, and the interactive Audit Workbench UI at `/` (with drag-and-drop dataset & policy upload, Decision Accuracy KPI, CSV export, and MongoDB Essentials inspection).

## Known Limitations
* **Shuffled Train/Test Split & Duplicates:** Evaluating `dev.json` standalone in batch mode cannot see the original bill if its duplicate pair was placed in `sealed_test.json` (2 pairs in `dev.json`).
* **Offline PDF Policy Upload:** Uploading `.pdf` policies via `/api/upload-policy` requires `pymupdf` (`fitz`); `.md` and `.txt` work natively with zero extra dependencies.
* **Free-Tier LLM Rate Limits:** Rapid sequential batches on Groq free tier can hit `429 Too Many Requests`, which triggers automatic fallback to `openai/gpt-oss-20b` and deterministic rules.
