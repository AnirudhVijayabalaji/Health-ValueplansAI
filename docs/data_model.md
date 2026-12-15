# Data Model & MongoDB Design (`Member 2`)

## 1. Overview & MongoDB Adaptation
Per the team architecture, Member 2 owns the persistence layer, constraint enforcement, duplicate-bill detection, daily meal-cap aggregation, 50k-row query benchmarking, and FastAPI service. Instead of PostgreSQL, this implementation uses **MongoDB 7.0** (`pymongo`) with:
- `$jsonSchema` collection validators (`validationLevel: "strict"`, `validationAction: "error"`) in [`db/schema.py`](../db/schema.py) and [`db/init_mongo.js`](../db/init_mongo.js), mirrored by Python-side validation (`validate_claim_document`, `validate_audit_document`) so constraints are enforced consistently in both `mongod` and `mongomock`.
- Unique business-key, partial unique duplicate-bill, and compound hot-query indexes in [`db/indexes.py`](../db/indexes.py).

## 2. Tool & Technology Rationale

### Why MongoDB over PostgreSQL, SQLite, or Redis
- **vs. PostgreSQL**: Messy LLM-extracted claims (`ExtractedClaim`) contain nested structures (`travel_dates: {start, end}`), variable arrays (`missing_fields`), nullable fields (`bill_number`, `gst_number`), and evolving kickoff attributes (`pre_approved`). MongoDB stores these natively as BSON documents without ORM impedance or table migrations, while still enforcing relational-grade rules via `$jsonSchema` validators, a partial unique duplicate-bill index (`idx_claims_unique_duplicate_bill`), and aggregation pipelines (`$group` / `$setWindowFields`).
- **vs. SQLite**: SQLite relies on single-writer file locking and lacks native `$jsonSchema` enforcement, partial BSON range/type indexes, and server-side aggregation stages—making MongoDB better suited for concurrent API writes and 50k-row indexed query benchmarks.
- **vs. Redis**: Redis excels as an ephemeral cache, whereas expense auditing requires durable storage, strict schema validation, and multi-field compound secondary indexes (`(employee_id, bill_date, category)`) across 50k+ historical claims.

### Why `pymongo` + `mongomock` over ODMs (Beanie / MongoEngine) or `motor`
- **vs. Beanie / MongoEngine**: Using `pymongo` directly avoids extra ODM abstraction layers while Pydantic (`ExtractedClaim`, `SqlCheckResult`, `DecisionResult`) handles strict contract validation. It also pairs directly with `mongomock` for zero-dependency offline/CI unit tests (`tests/test_db_api.py`).
- **vs. Motor (async)**: Keeping `db/queries.py` synchronous allows both FastAPI (via its threadpool) and synchronous batch/evaluation scripts (`db/benchmark_plans.py`, M3's `evaluate.py`) to call the exact same functions without async event-loop boilerplate.

## 3. Collections & Constraints

### `employees`
- **Primary Business Key**: `employee_id` (`idx_employees_employee_id_unique`, unique)
- **Required Fields**: `employee_id` (non-empty string), `grade` (non-empty string)
- **Optional Fields**: `department` (string | null)

### `claims`
- **Primary Business Key**: `claim_id` (`idx_claims_claim_id_unique`, unique)
- **Employee Reference**: `employee_id` (string, auto-linked/upserted in `employees` on bill check)
- **CHECK-equivalent Constraints**:
  - `amount`: numeric, strictly `> 0` (`exclusiveMinimum: true`)
  - `bill_date`: string matching `^\d{4}-\d{2}-\d{2}$`
  - `category`: enum `["meal", "travel", "lodging", "hotel", "flight", "transport", "cab", "supplies", "communication", "other"]` (aliases `meals`/`food`/`dining` normalize to `meal`)
  - `status`: enum `["pending", "approve", "reject", "needs_more_info"]`
- **Kickoff Data-Layer Field**:
  - `pre_approved` (`bool`, default `false`): supports kickoff policy exceptions (e.g., pre-approved client meals or exceptions).

### `decision_audits`
- **Primary Business Key**: `claim_id` (`idx_audits_claim_id_unique`, unique)
- **Constraints**:
  - `decision`: enum `["approve", "reject", "needs_more_info"]`
  - `rule_number`: non-empty string
  - `recorded_at`: ISO-8601 UTC timestamp string
  - `sql_check_snapshot`: embedded `SqlCheckResult` snapshot

## 4. Index Strategy (`db/indexes.py`)

| Collection | Index Name | Keys | Options / Rationale |
| :--- | :--- | :--- | :--- |
| `employees` | `idx_employees_employee_id_unique` | `(employee_id: 1)` | `unique: true` — O(log N) employee lookup |
| `claims` | `idx_claims_claim_id_unique` | `(claim_id: 1)` | `unique: true` — unique claim ID & fast status update |
| `claims` | `idx_claims_unique_duplicate_bill` | `(vendor: 1, bill_number: 1, bill_date: 1)` | `unique: true`, `partialFilterExpression: { bill_number: { $gt: "" } }` — prevents duplicate bills at DB level, enables `IXSCAN` on equality filters, and permits multiple messy claims with missing/`null` `bill_number` |
| `claims` | `idx_claims_emp_date_cat` | `(employee_id: 1, bill_date: 1, category: 1)` | Compound equality index covering daily meal-cap aggregation and `prior_claims_count` |
| `claims` | `idx_claims_status_date` | `(status: 1, bill_date: -1)` | Supports audit reporting & pending queue queries |
| `decision_audits` | `idx_audits_claim_id_unique` | `(claim_id: 1)` | `unique: true` — idempotent upsert per claim |
| `decision_audits` | `idx_audits_decision_recorded` | `(decision: 1, recorded_at: -1)` | Supports error/decision breakdown queries |

## 5. Aggregation & ACID Audit Writes (`db/queries.py`)
- **Daily Meal Total**: `compute_daily_meal_total()` aggregates `claims` matching `(employee_id, bill_date, category="meal")` and sums `amount` (compatible with both MongoDB and `mongomock`). `build_daily_meal_window_pipeline()` also provides the MongoDB 5.0+ `$setWindowFields` equivalent of `SUM(amount) OVER (PARTITION BY employee_id, bill_date)`.
- **Duplicate Conflict Handling**: `check_and_record_bill()` inserts the validated claim; if `DuplicateKeyError` is raised on `idx_claims_unique_duplicate_bill`, it queries the conflicting `claim_id` and returns `SqlCheckResult(is_duplicate=True, duplicate_bill_id=...)` without double-recording.
- **Audit Atomicity**: `save_decision_audit()` writes to `decision_audits` and updates `claims.status` inside a MongoDB multi-document transaction (`client.start_session()` / `session.start_transaction()`) when connected to a replica set or `mongos`, falling back cleanly on standalone `mongod` / `mongomock`.

## 6. Query Plan Benchmarking (`db/benchmark_plans.py`)
Captured on **MongoDB 9.0.9** over **50,000** synthetic claim documents (`python -m db.benchmark_plans --rows 50000`):

| Query | Before (`COLLSCAN`) | After (`IXSCAN`) | Docs Examined (Before -> After) | Keys Examined (Before -> After) |
| :--- | :--- | :--- | :--- | :--- |
| `duplicate_bill_lookup` | `COLLSCAN` (`146 ms`, `nReturned=1`) | `IXSCAN` (`15 ms`, `nReturned=1`) | `50,000 -> 1` | `0 -> 1` |
| `daily_meal_aggregation` | `COLLSCAN` (`83 ms`, `nReturned=1`) | `IXSCAN` (`8 ms`, `nReturned=1`) | `50,000 -> 12` | `0 -> 12` |
| `employee_history_lookup` | `COLLSCAN` (`116 ms`, `nReturned=100`) | `IXSCAN` (`0 ms`, `nReturned=100`) | `50,000 -> 100` | `0 -> 100` |
