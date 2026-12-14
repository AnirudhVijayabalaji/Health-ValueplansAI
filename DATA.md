# DATA.md

## Dataset Documentation: Health-ValueplansAI Track A

### 1. all_claims.json
- 100 synthetic expense claims with edge cases (valid, meal cap breaches, duplicates, missing/invalid fields, policy rejects, alcohol, math mismatches).
- Each claim includes: claim_id, employee_id, grade, trip_purpose, travel_dates, vendor, bill_date, bill_number, amount, category, gst_number, items, raw_text, label.

### 2. raw_bills/
- Directory of 100 text files, one per claim, containing bill details as plain text.

### 3. dev.json
- 70-claim training/dev set, stratified by category.

### 4. sealed_test.json
- 30-claim test set (labels removed for evaluation).

### 5. sealed_test_labels.json
- True labels for sealed_test.json (for evaluation only).

### 6. history_50k.csv
- 50,000 historical claim rows: history_id, employee_id, vendor, bill_number, bill_date, amount, category, gst_number.

### 7. Extraction Scripts
- src/extract.py: Level 1 extractor (PyMuPDF, Gemini Flash, Pydantic, regex fallback).
- src/baseline.py: Non-LLM regex/keyword baseline extractor.

### 8. Tests
- tests/test_extract.py: Pytest suite for extractor correctness, LLM fallback, and split leak guard.

---

All data generated with seed=42 for reproducibility. See policy/policy_v1.md for rules.
