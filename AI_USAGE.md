# AI Usage & Verification Log (`AI_USAGE.md`)

## AI Tools & Agents Used
* **Coding Agents / Assistants:** Antigravity, GitHub Copilot, Claude / Gemini / ChatGPT (used for scaffolding, test generation, schema/query optimization, and UI integration).
* **Runtime LLM (Track A):** Groq API (`openai/gpt-oss-120b` primary, `openai/gpt-oss-20b` fallback) for policy reasoning on ambiguous claims.

## 3 Places Where the AI Was Wrong & How Our Team Caught It

1. **M1 — Substring Match False Positives on Prohibited Keywords (`Rule 6`):**
   * **What the AI wrote:** Checked `any(kw in raw_text for kw in {"alcohol", "bar", ...})` directly against bill text.
   * **How we caught it:** Running `evaluate.py` on `dev.json` and `sample_unlabelled_judges.json` showed valid coffee-shop bills (`Vendor: Barista` and `Bill Number: BAR-1001`) getting rejected under Rule 6.
   * **Fix:** Replaced substring matching with a word-boundary regex (`\b...\b`) and stripped `Bill Number:` lines before scanning.

2. **M2 / M3 — Pydantic Model vs. `dict` Contract Mismatch (`AttributeError: 'ExtractedClaim' object has no attribute 'get'`):**
   * **What the AI wrote:** `src/api.py` passed a Pydantic `ExtractedClaim` object into `decide_claim()`, while `src/decide.py` called `claim.get("claim_id")` assuming a Python `dict`.
   * **How we caught it:** Caught immediately by `tests/test_db_api.py::test_api_evaluate_end_to_end_and_overrides` during integration testing.
   * **Fix:** Added `_to_dict()` normalization in `src/decide.py` and fixed `daily_meal_total` double-counting when `db/queries.py` already included the current bill.

3. **M3 — Frontend Policy Clause Regex Mismatch (`Clause unavailable`):**
   * **What the AI wrote:** `policyClauses()` in `static/index.html` only matched `## R1.` headings, while `policy/policy_v1.md` used `## Rule 1:` headings.
   * **How we caught it:** Manual UI inspection on `J-001` showed `Clause unavailable` when expanding Rule 2.
   * **Fix:** Updated `policyClauses()` in `static/index.html` to parse both `Rule X:` and `RX.` formats and index both keys.
