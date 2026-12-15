# Evaluation & Error Analysis Report (`docs/eval_report.md`)

## 1. Decision Accuracy Summary
Evaluated using `python -m src.evaluate` against `policy/policy_v1.md`:

| Dataset | Claims | Labelled | Correct | Decision Accuracy | Error Buckets |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `data/all_claims.json` (Full synthetic set) | 100 | 100 | 99 | **99.0%** | `reject->needs_more_info`: 1 |
| `data/dev.json` (70% dev split) | 70 | 70 | 66 | **94.29%** | `reject->approve`: 2, `approve->reject`: 2 |
| `data/sealed_test.json` (30% unlabelled) | 30 | 0 | — | Unlabelled (`null`) | Output saved to `data/predictions.csv` |

## 2. Automated Test Suite
* **`python -m pytest -v`:** **37 / 37 passed** (`tests/test_db_api.py`, `tests/test_decide_eval.py`, `tests/test_extract.py`).
* Covers schema validation, unique duplicate-bill index, daily meal-cap aggregation, API endpoints (`/health`, `/version`, `/evaluate`), policy RAG retrieval, dynamic `PolicyRAG.from_text()`, and extraction.

## 3. MongoDB 50,000-Row Query Plan Evidence
Measured via `python -m db.benchmark_plans --rows 50000` on MongoDB 9.0.9:
* `duplicate_bill_lookup`: `COLLSCAN` (50,000 docs, 146 ms) $\rightarrow$ `IXSCAN` (1 doc, 15 ms)
* `daily_meal_aggregation`: `COLLSCAN` (50,000 docs, 83 ms) $\rightarrow$ `IXSCAN` (12 docs, 8 ms)
* `employee_history_lookup`: `COLLSCAN` (50,000 docs, 116 ms) $\rightarrow$ `IXSCAN` (100 docs, 0 ms)

## 4. Error Analysis & Fixes Made
1. **Substring Keyword False Positives (`Rule 6`):** `"bar"` in `PROHIBITED_KEYWORDS` initially matched `"Barista"` and `"Bill Number: BAR-1001"`. Fixed with word-boundary regex excluding `Bill Number:` lines.
2. **Batch Daily Meal Cap Ordering (`Rule 2`):** Sequential accumulation in `evaluate.py` approved the first meal (`₹500`) and only rejected the second (`₹450`) even though the day total (`₹950`) exceeded `₹800`. Pre-computing deduplicated employee-day totals in `evaluate.py` aligned batch decisions with M1's ground truth and the UI meal meter, raising `dev.json` accuracy from `71.43%` $\rightarrow$ `94.29%` and `all_claims.json` to `99.0%`.
3. **Remaining `dev.json` Mismatches (4/70):** Caused solely by the random 70/30 split separating 2 duplicate pairs across `dev.json` and `sealed_test.json`, reversing which claim appeared first.
4. **Remaining `all_claims.json` Mismatch (1/100):** One high-value claim (`>= ₹2,500`) with an empty `gst_number` was labelled `reject` in `generate_claims.py` while `decide.py` returned `needs_more_info` per `Rule 3`.
