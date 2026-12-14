import json
import os
from datetime import datetime
from typing import Dict, Any, Optional
from src.rag_policy import PolicyRAG

VALID_DECISIONS = {"approve", "reject", "needs_more_info"}
DEFAULT_MEAL_CAP = 1500.0
GST_THRESHOLD = 2500.0
PROHIBITED_KEYWORDS = {"alcohol", "liquor", "bar", "spa", "wellness", "entertainment", "fine", "penalty"}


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

    if amount > GST_THRESHOLD and any(k in category for k in ("meal", "food", "lodging", "hotel", "travel", "flight")):
        if not claim.get("gst_number"):
            return {
                "claim_id": claim_id,
                "decision": "needs_more_info",
                "rule_number": "Rule 3",
                "reason": f"Claim amount ₹{amount:.2f} exceeds ₹{GST_THRESHOLD:.0f} and requires a valid GST number.",
            }

    # 3. Daily meal cap check (Rule 2)
    if any(k in category for k in ("meal", "food", "dining", "lunch", "dinner", "breakfast")):
        prior_meal = float(sql_check.get("daily_meal_total") or 0.0)
        if prior_meal + amount > DEFAULT_MEAL_CAP:
            return {
                "claim_id": claim_id,
                "decision": "reject",
                "rule_number": "Rule 2",
                "reason": f"Daily meal total ₹{prior_meal + amount:.2f} exceeds ₹{DEFAULT_MEAL_CAP:.0f} cap.",
            }

    # 4. Travel date window check (Rule 4)
    bill_dt = _parse_date(claim.get("bill_date"))
    travel_dates = claim.get("travel_dates") or {}
    start_dt = _parse_date(travel_dates.get("start"))
    end_dt = _parse_date(travel_dates.get("end"))
    if bill_dt and start_dt and end_dt and not (start_dt <= bill_dt <= end_dt):
        return {
            "claim_id": claim_id,
            "decision": "reject",
            "rule_number": "Rule 4",
            "reason": f"Bill date {claim.get('bill_date')} is outside approved travel window ({travel_dates.get('start')} to {travel_dates.get('end')}).",
        }

    # 5. Prohibited category check (Rule 6)
    raw_text = str(claim.get("raw_text") or "").lower()
    if any(kw in category or kw in raw_text for kw in PROHIBITED_KEYWORDS):
        return {
            "claim_id": claim_id,
            "decision": "reject",
            "rule_number": "Rule 6",
            "reason": "Claim contains a prohibited expense category (alcohol/entertainment/spa/fine).",
        }

    return None


def _call_groq_llm(prompt: str) -> Optional[Dict[str, str]]:
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        from groq import Groq
        client = Groq(api_key=api_key)
        resp = client.chat.completions.create(
            model=os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
            messages=[
                {"role": "system", "content": "You are a strict corporate expense auditor. Return valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        return json.loads(resp.choices[0].message.content)
    except Exception:
        return None


def decide_claim(
    claim: Dict[str, Any],
    sql_check: Dict[str, Any],
    rag: Optional[PolicyRAG] = None,
    policy_path: str = "policy/policy_v1.md",
) -> Dict[str, str]:
    """
    Level 2 Hybrid Decision Engine:
    1. Deterministic SQL & schema guardrails.
    2. Hybrid Policy RAG retrieval.
    3. Constrained Groq LLM reasoning with rule-citation validation & deterministic fallback.
    """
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
    prompt = (
        f"Evaluate this expense claim against the retrieved policy rules.\n\n"
        f"Claim:\n{json.dumps(claim, default=str)}\n\n"
        f"SQL Check:\n{json.dumps(sql_check, default=str)}\n\n"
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
