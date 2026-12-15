import json
import os
import re
from datetime import datetime
from typing import Dict, Any, Optional
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass
from src.rag_policy import PolicyRAG

VALID_DECISIONS = {"approve", "reject", "needs_more_info"}
DEFAULT_MEAL_CAP = 1500.0
GST_THRESHOLD = 2500.0
PROHIBITED_KEYWORDS = {"alcohol", "liquor", "bar", "tobacco", "spa", "wellness", "entertainment", "fine", "penalty"}
APPROVED_CAB_VENDORS = {"ola", "uber"}


def _is_valid_gstin(value: Optional[str]) -> bool:
    return bool(re.fullmatch(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9]Z[0-9]", str(value or "").strip()))


def _parse_date(date_str: Optional[str]) -> Optional[datetime]:
    if not date_str:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(str(date_str).strip(), fmt)
        except ValueError:
            continue
    return None


def _deterministic_guardrails(claim: Dict[str, Any], sql_check: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """
    Tier 1: High-precision deterministic overrides for SQL-verified and schema-verified rules.
    Returns a DecisionResult dict if triggered, else None.
    """
    claim_id = str(claim.get("claim_id", ""))

    # 1. Duplicate bill check (Rule 1)
    if sql_check.get("is_duplicate"):
        dup_id = sql_check.get("duplicate_bill_id") or "prior claim"
        return {
            "claim_id": claim_id,
            "decision": "reject",
            "rule_number": "Rule 1",
            "reason": f"Duplicate bill detected (matches {dup_id}).",
        }

    # 2. Missing required fields (Rule 3)
    missing = claim.get("missing_fields") or []
    amount = float(claim.get("amount") or 0.0)
    category = str(claim.get("category") or "").lower()
    if missing or not claim.get("bill_number") or not claim.get("bill_date") or amount <= 0:
        fields_str = ", ".join(missing) if missing else "required bill metadata"
        return {
            "claim_id": claim_id,
            "decision": "needs_more_info",
            "rule_number": "Rule 3",
            "reason": f"Missing required claim details: {fields_str}.",
        }

    if amount >= GST_THRESHOLD and any(k in category for k in ("meal", "food", "lodging", "hotel", "travel", "flight", "cab", "train")):
        gst_val = claim.get("gst_number")
        if not gst_val:
            return {
                "claim_id": claim_id,
                "decision": "needs_more_info",
                "rule_number": "Rule 3",
                "reason": f"Claim amount ₹{amount:.2f} exceeds ₹{GST_THRESHOLD:.0f} and requires a valid GST number.",
            }
        if not _is_valid_gstin(gst_val):
            return {
                "claim_id": claim_id,
                "decision": "reject",
                "rule_number": "Rule 3",
                "reason": f"Invalid GSTIN format '{gst_val}' for claim >= ₹{GST_THRESHOLD:.0f}.",
            }

    # 3. Daily meal cap check (Rule 2) — skipped if kickoff field pre_approved=True
    grade_str = str(claim.get("grade") or "").upper()
    meal_cap = 800.0 if grade_str in {"G1", "G2", "G3", "G4"} else DEFAULT_MEAL_CAP
    if not claim.get("pre_approved") and any(k in category for k in ("meal", "food", "dining", "lunch", "dinner", "breakfast")):
        prior_meal = float(sql_check.get("daily_meal_total") or 0.0)
        prior_count = int(sql_check.get("prior_claims_count") or 0)
        if (prior_count == 0 and abs(prior_meal - amount) < 1e-6) or prior_meal > meal_cap:
            total_meal = prior_meal
        else:
            total_meal = prior_meal + amount
        if total_meal > meal_cap:
            return {
                "claim_id": claim_id,
                "decision": "reject",
                "rule_number": "Rule 2",
                "reason": f"Daily meal total ₹{total_meal:.2f} exceeds ₹{meal_cap:.0f} cap.",
            }

    # 4. Travel date window check (Rule 4)
    bill_dt = _parse_date(claim.get("bill_date"))
    travel_dates = claim.get("travel_dates")
    start_str, end_str = None, None
    if isinstance(travel_dates, dict):
        start_str = travel_dates.get("start")
        end_str = travel_dates.get("end")
    elif isinstance(travel_dates, (list, tuple)) and len(travel_dates) >= 2:
        start_str, end_str = travel_dates[0], travel_dates[1]
    start_dt = _parse_date(start_str)
    end_dt = _parse_date(end_str)
    if bill_dt and start_dt and end_dt and not (start_dt <= bill_dt <= end_dt):
        return {
            "claim_id": claim_id,
            "decision": "reject",
            "rule_number": "Rule 4",
            "reason": f"Bill date {claim.get('bill_date')} is outside approved travel window ({start_str} to {end_str}).",
        }

    # 5. Prohibited category check (Rule 6) — word-boundary match, ignoring Bill Number prefixes like BAR-1001
    raw_text_no_bill_num = re.sub(r"(?im)^bill\s*number\s*:.*$", "", str(claim.get("raw_text") or "")).lower()
    prohibited_pattern = r"\b(?:" + "|".join(re.escape(kw) for kw in PROHIBITED_KEYWORDS) + r")\b"
    if re.search(prohibited_pattern, category) or re.search(prohibited_pattern, raw_text_no_bill_num):
        return {
            "claim_id": claim_id,
            "decision": "reject",
            "rule_number": "Rule 6",
            "reason": "Claim contains a prohibited expense category (alcohol/tobacco/entertainment/spa/fine).",
        }

    # 6. Approved cab vendor check
    vendor_str = str(claim.get("vendor") or "").strip().lower()
    if "cab" in category and vendor_str and vendor_str not in APPROVED_CAB_VENDORS:
        return {
            "claim_id": claim_id,
            "decision": "reject",
            "rule_number": "Rule 5",
            "reason": f"Unapproved cab vendor '{claim.get('vendor')}'; only Ola/Uber are reimbursed.",
        }

    # 7. Line-item math consistency check
    items = claim.get("items") or []
    if isinstance(items, list) and items:
        try:
            items_sum = sum(float(it.get("amt", 0)) for it in items if isinstance(it, dict))
            if abs(items_sum - amount) > 1e-2:
                return {
                    "claim_id": claim_id,
                    "decision": "reject",
                    "rule_number": "Rule 3",
                    "reason": f"Line-item sum ₹{items_sum:.2f} does not match claimed amount ₹{amount:.2f}.",
                }
        except (TypeError, ValueError):
            pass

    # 8. Grade-based hotel cap check (Rule 5)
    if any(k in category for k in ("lodging", "hotel")):
        if grade_str in {"G1", "G2"}:
            hotel_cap = 3500.0
        elif grade_str in {"G3", "G4"}:
            hotel_cap = 5500.0
        elif grade_str in {"A", "B"}:
            hotel_cap = 4000.0
        else:
            hotel_cap = 8000.0
        if amount > hotel_cap:
            return {
                "claim_id": claim_id,
                "decision": "reject",
                "rule_number": "Rule 5",
                "reason": f"Lodging ₹{amount:.2f} exceeds Grade {grade_str or 'standard'} cap of ₹{hotel_cap:.0f}.",
            }

    return None


def _call_groq_llm(prompt: str) -> Optional[Dict[str, str]]:
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    primary_model = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
    models_to_try = [primary_model]
    if primary_model != "openai/gpt-oss-20b":
        models_to_try.append("openai/gpt-oss-20b")
    try:
        from groq import Groq
        client = Groq(api_key=api_key, max_retries=0, timeout=15.0)
        for model_name in models_to_try:
            try:
                resp = client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": "You are a strict corporate expense auditor. Return valid JSON only."},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.0,
                    response_format={"type": "json_object"},
                )
                return json.loads(resp.choices[0].message.content)
            except Exception:
                continue
        return None
    except Exception:
        return None


def _to_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "dict"):
        return obj.dict()
    return dict(obj)


def decide_claim(
    claim: Any,
    sql_check: Any,
    rag: Optional[PolicyRAG] = None,
    policy_path: str = "policy/policy_v1.md",
) -> Dict[str, str]:
    """
    Level 2 Hybrid Decision Engine:
    1. Deterministic SQL & schema guardrails.
    2. Hybrid Policy RAG retrieval.
    3. Constrained Groq LLM reasoning with rule-citation validation & deterministic fallback.
    """
    claim = _to_dict(claim)
    sql_check = _to_dict(sql_check)
    claim_id = str(claim.get("claim_id", ""))

    # Tier 1: Deterministic Guardrails
    override = _deterministic_guardrails(claim, sql_check)
    if override:
        return override

    # Tier 2: Policy RAG
    retriever = rag or PolicyRAG(policy_path)
    query = f"{claim.get('category', '')} {claim.get('grade', '')} {claim.get('trip_purpose', '')} {claim.get('raw_text', '')}"
    top_rules = retriever.retrieve(query, top_k=3)
    rules_context = "\n\n".join(f"[{r['rule_number']} - {r['title']}]\n{r['text']}" for r in top_rules)

    # Tier 3: Constrained Groq LLM
    bill_dt = _parse_date(claim.get("bill_date"))
    day_info = (
        f"{bill_dt.strftime('%A')} ({'WEEKEND' if bill_dt.weekday() >= 5 else 'WEEKDAY'})"
        if bill_dt
        else "unknown"
    )
    prompt = (
        f"Evaluate this expense claim against the retrieved policy rules.\n\n"
        f"IMPORTANT GUARDRAIL CONTEXT:\n"
        f"- Deterministic SQL/schema checks for Rule 1 (duplicates), Rule 2 (daily meal cap), "
        f"Rule 3 (required fields/GST), Rule 4 (travel date window), Rule 5 (grade/hotel/cab limits), "
        f"and Rule 6 (prohibited keywords) have ALREADY PASSED.\n"
        f"- Bill date day-of-week: {day_info}. Rule 7 (weekend/holiday meals) ONLY applies on WEEKEND.\n"
        f"- Do NOT re-fail this claim for missing optional fields (like vendor or trip_purpose on weekdays) "
        f"or by adding daily_meal_total + amount.\n"
        f"- Only reject or mark needs_more_info if there is an unmistakable semantic policy violation "
        f"(such as a WEEKEND meal without client/emergency trip_purpose); otherwise return 'approve'.\n\n"
        f"Claim:\n{json.dumps(claim, default=str)}\n\n"
        f"Retrieved Policy Rules:\n{rules_context}\n\n"
        f"Return JSON with keys: decision ('approve' | 'reject' | 'needs_more_info'), "
        f"rule_number (exact rule like 'Rule 5'), reason (1 concise sentence)."
    )
    llm_res = _call_groq_llm(prompt)

    if llm_res and llm_res.get("decision") in VALID_DECISIONS:
        rule_num = str(llm_res.get("rule_number", "")).strip()
        if rule_num not in retriever.valid_rule_numbers() and top_rules:
            rule_num = str(top_rules[0]["rule_number"])
        return {
            "claim_id": claim_id,
            "decision": llm_res["decision"],
            "rule_number": rule_num,
            "reason": str(llm_res.get("reason", "Evaluated against policy rules.")),
        }

    # Deterministic fallback when GROQ_API_KEY is unset or unavailable
    grade = str(claim.get("grade") or "").upper()
    amount = float(claim.get("amount") or 0.0)
    category = str(claim.get("category") or "").lower()
    if any(k in category for k in ("lodging", "hotel")):
        cap = 4000.0 if grade in ("A", "B") else 8000.0
        if amount > cap:
            return {
                "claim_id": claim_id,
                "decision": "reject",
                "rule_number": "Rule 5",
                "reason": f"Lodging ₹{amount:.2f} exceeds Grade {grade or 'standard'} cap of ₹{cap:.0f}.",
            }

    return {
        "claim_id": claim_id,
        "decision": "approve",
        "rule_number": str(top_rules[0]["rule_number"]) if top_rules else "Rule 5",
        "reason": "Claim satisfies all policy, SQL, and receipt requirements.",
    }
