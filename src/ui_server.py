"""Local HTTP helper for the expense-claim audit workbench."""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
DATA_FILE = ROOT / "data" / "dev.json"
POLICY_FILE = ROOT / "policy" / "policy_v1.md"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import baseline as baseline_module  # noqa: E402
import evaluate as evaluate_module  # noqa: E402
import extract as extract_module  # noqa: E402
import rag_policy as rag_policy_module  # noqa: E402
from db import queries as db_queries  # noqa: E402

ACTIVE_POLICY_NAME: str = POLICY_FILE.name
ACTIVE_POLICY_TEXT: str | None = None


def load_dev_claims() -> list[dict[str, Any]]:
    with DATA_FILE.open(encoding="utf-8") as source:
        return json.load(source)


def load_policy() -> str:
    return ACTIVE_POLICY_TEXT if ACTIVE_POLICY_TEXT is not None else POLICY_FILE.read_text(encoding="utf-8")


def get_active_rag() -> rag_policy_module.PolicyRAG:
    return rag_policy_module.PolicyRAG.from_text(load_policy())


def upload_policy(payload: dict[str, Any]) -> dict[str, Any]:
    global ACTIVE_POLICY_NAME, ACTIVE_POLICY_TEXT
    filename = str(payload.get("filename") or "uploaded_policy.md")
    if payload.get("pdf_base64"):
        import base64
        try:
            import fitz  # type: ignore
        except ImportError as exc:
            raise ValueError("PDF policy upload requires 'pymupdf' (fitz). Upload a .md or .txt file instead.") from exc
        pdf_bytes = base64.b64decode(payload["pdf_base64"])
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            content = "\n".join(page.get_text() for page in doc)
    else:
        content = str(payload.get("content") or "").strip()

    if not content:
        raise ValueError("Uploaded policy file is empty.")

    rag = rag_policy_module.PolicyRAG.from_text(content)
    if not rag.rules:
        raise ValueError("No numbered rules found. Use headings like '## Rule 1: Title' or '## R1. Title'.")

    ACTIVE_POLICY_NAME = filename
    ACTIVE_POLICY_TEXT = content
    return {
        "filename": filename,
        "rule_count": len(rag.rules),
        "rules": [{"rule_number": r.rule_number, "title": r.title} for r in rag.rules],
        "policy": content,
    }


def _to_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "dict"):
        return value.dict()
    return dict(value)


def _extract(raw_text: str, claim_id: str) -> tuple[dict[str, Any], str]:
    requested_extractor = getattr(extract_module, "extract_claim", None)
    if callable(requested_extractor):
        result = requested_extractor(raw_text, claim_id)
        return _to_dict(result), "extract_claim"

    gemini_extractor = getattr(extract_module, "gemini_extract", None)
    if callable(gemini_extractor):
        try:
            return _to_dict(gemini_extractor(raw_text, claim_id)), "gemini_extract"
        except Exception:
            fallback = extract_module.regex_extract(raw_text, claim_id)
            return _to_dict(fallback), "regex_fallback"

    fallback = extract_module.regex_extract(raw_text, claim_id)
    return _to_dict(fallback), "regex_fallback"


def _gstin_format_valid(value: Any) -> bool:
    return bool(re.fullmatch(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9]Z[0-9]", str(value or "").upper()))


def _gstin_checksum_valid(value: Any) -> bool:
    gstin = str(value or "").upper()
    if not _gstin_format_valid(gstin):
        return False
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    factor = 2
    total = 0
    for character in reversed(gstin[:14]):
        product = alphabet.index(character) * factor
        total += product // 36 + product % 36
        factor = 1 if factor == 2 else 2
    return alphabet[(36 - total % 36) % 36] == gstin[-1]


def _date_in_window(bill_date: str, travel_dates: list[str]) -> bool:
    if len(travel_dates) < 2 or not bill_date:
        return True
    try:
        current = date.fromisoformat(bill_date)
        start = date.fromisoformat(travel_dates[0])
        end = date.fromisoformat(travel_dates[1])
    except (TypeError, ValueError):
        return False
    return start <= current <= end


def _normalize_missing_fields(claim: dict[str, Any]) -> None:
    missing = list(claim.get("missing_fields") or [])
    resolved = {
        "amount": claim.get("amount") is not None,
        "bill_date": bool(claim.get("bill_date")),
        "employee_id": bool(claim.get("employee_id")),
        "grade": bool(claim.get("grade")),
        "trip_purpose": bool(claim.get("trip_purpose")),
        "travel_dates": bool(claim.get("travel_dates")),
        "vendor": bool(claim.get("vendor")),
        "bill_number": bool(claim.get("bill_number")),
        "category": bool(claim.get("category")),
    }
    amount = claim.get("amount")
    try:
        gstin_required = amount is not None and float(amount) >= 2500
    except (TypeError, ValueError):
        gstin_required = False
    resolved["gst_number"] = not gstin_required or bool(claim.get("gst_number"))
    claim["missing_fields"] = [field for field in missing if not resolved.get(field, False)]
    claim["missing_fields"].extend(field for field, present in resolved.items() if not present and field not in claim["missing_fields"])
    claim["needs_more_info"] = bool(claim["missing_fields"])


def _evaluate_policy(
    claim: dict[str, Any],
    claims: list[dict[str, Any]],
    raw_text: str,
    excluded_claim_id: str | None = None,
) -> dict[str, Any]:
    amount = claim.get("amount")
    try:
        amount_value = float(amount) if amount is not None else None
    except (TypeError, ValueError):
        amount_value = None
    bill_date = str(claim.get("bill_date") or "")
    category = str(claim.get("category") or "").lower()
    vendor = str(claim.get("vendor") or "").strip()
    employee_id = str(claim.get("employee_id") or "")
    bill_number = str(claim.get("bill_number") or "")
    grade = str(claim.get("grade") or "").upper()
    gstin = str(claim.get("gst_number") or "")
    travel_dates = claim.get("travel_dates") or []

    duplicate = False
    meal_total = 0.0
    counted_meal_bills: set[tuple[Any, ...]] = set()
    for record in claims:
        if record.get("claim_id") == excluded_claim_id:
            continue
        record_amount = record.get("amount")
        composite_match = (
            record.get("vendor") == vendor
            and record.get("bill_number") == bill_number
            and record.get("bill_date") == bill_date
            and record_amount is not None
            and amount_value is not None
            and float(record_amount) == amount_value
        )
        if composite_match:
            duplicate = True
        if (
            category == "meal"
            and record.get("category") == "meal"
            and record.get("employee_id") == employee_id
            and record.get("bill_date") == bill_date
            and record_amount is not None
            and record.get("claim_id") != excluded_claim_id
        ):
            meal_key = (record.get("vendor"), record.get("bill_number"), record.get("bill_date"), float(record_amount))
            if meal_key not in counted_meal_bills:
                meal_total += float(record_amount)
                counted_meal_bills.add(meal_key)
    if category == "meal" and amount_value is not None:
        current_meal_key = (vendor, bill_number, bill_date, amount_value)
        if current_meal_key not in counted_meal_bills:
            meal_total += amount_value

    rule_number = "R1"
    decision = "approve"
    reason = "Required fields are present and no checked policy rule is breached."
    missing = list(claim.get("missing_fields") or [])
    required = {
        "employee_id": employee_id,
        "grade": grade,
        "trip_purpose": claim.get("trip_purpose"),
        "travel_dates": travel_dates,
        "vendor": vendor,
        "bill_date": bill_date,
        "bill_number": bill_number,
        "amount": amount_value,
        "category": category,
    }
    for field, value in required.items():
        if value in (None, "") and field not in missing:
            missing.append(field)

    if missing:
        decision, rule_number = "needs_more_info", "R1"
        reason = f"Required evidence is missing: {', '.join(missing)}."
    elif duplicate:
        decision, rule_number = "reject", "R2"
        reason = "The vendor, bill number, bill date, and amount match another claim."
    elif category == "meal" and meal_total > 800:
        decision, rule_number = "reject", "R3"
        reason = f"Employee meal spend for {bill_date} totals ₹{meal_total:,.2f}, above ₹800."
    elif category in {"alcohol", "tobacco"} or re.search(r"\b(beer|wine|whisky|vodka|tobacco|cigarette)\b", raw_text, re.I):
        decision, rule_number = "reject", "R4"
        reason = "The receipt contains an excluded alcohol or tobacco item."
    elif category == "cab" and vendor.lower() not in {"ola", "uber"}:
        decision, rule_number = "reject", "R5"
        reason = f"Cab vendor {vendor!r} is not an approved ride-hailing provider."
    elif category == "hotel" and amount_value is not None and amount_value > (3500 if grade in {"G1", "G2"} else 5500):
        decision, rule_number = "reject", "R6"
        cap = 3500 if grade in {"G1", "G2"} else 5500
        reason = f"Hotel amount ₹{amount_value:,.2f} exceeds the {grade} cap of ₹{cap:,}."
    elif category == "train" and not re.search(r"\bPNR\s*[:#-]?\s*[0-9]{10}\b", raw_text, re.I):
        decision, rule_number = "needs_more_info", "R7"
        reason = "A 10-digit train PNR was not found on the receipt."
    elif amount_value is not None and amount_value >= 2500 and not _gstin_checksum_valid(gstin):
        decision, rule_number = "reject", "R8"
        reason = "A GSTIN with a valid 15-character format and checksum is required at ₹2,500 or above."
    elif not _date_in_window(bill_date, travel_dates):
        decision, rule_number = "reject", "R9"
        reason = "The bill date falls outside the approved travel date window."
    else:
        item_amounts = [
            float(value.replace(",", ""))
            for value in re.findall(
                r"^\s*[-*]\s*.+?:\s*(?:₹|INR)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*$",
                raw_text,
                re.M | re.I,
            )
        ]
        if len(item_amounts) >= 2 and abs(sum(item_amounts) - amount_value) > 0.01:
            decision, rule_number = "reject", "R10"
            reason = f"Item lines total ₹{sum(item_amounts):,.2f}, which differs from ₹{amount_value:,.2f}."

    return {
        "decision": decision,
        "rule_number": rule_number,
        "reason": reason,
        "duplicate": duplicate,
        "meal_total": meal_total if category == "meal" else None,
        "gstin_format_valid": _gstin_format_valid(gstin),
        "gstin_checksum_valid": _gstin_checksum_valid(gstin),
    }


def evaluate_live(payload: dict[str, Any]) -> dict[str, Any]:
    raw_text = str(payload.get("raw_text") or "")[:100_000]
    claim_id = str(payload.get("claim_id") or "LIVE-001")
    extracted, extraction_mode = _extract(raw_text, claim_id)
    context = payload.get("context") or {}
    for field in ("employee_id", "grade", "trip_purpose", "travel_dates", "bill_date", "amount"):
        if field in context and context[field] not in (None, ""):
            extracted[field] = context[field]
    _normalize_missing_fields(extracted)

    claims = load_dev_claims()
    verdict = _evaluate_policy(
        extracted,
        claims,
        raw_text,
        excluded_claim_id=payload.get("exclude_claim_id"),
    )
    baseline_extractor = getattr(baseline_module, "baseline_extract", None)
    baseline_result = _to_dict(baseline_extractor(raw_text, claim_id)) if callable(baseline_extractor) else dict(extracted)
    for field in ("employee_id", "grade", "trip_purpose", "travel_dates", "bill_date", "amount"):
        if field in context and context[field] not in (None, ""):
            baseline_result[field] = context[field]
    _normalize_missing_fields(baseline_result)
    baseline_decider = getattr(baseline_module, "baseline_decide", None)
    if callable(baseline_decider):
        try:
            baseline_verdict = baseline_decider(baseline_result)
        except Exception as error:
            baseline_verdict = {"error": str(error), **_evaluate_policy(baseline_result, claims, raw_text)}
    else:
        baseline_verdict = _evaluate_policy(baseline_result, claims, raw_text)

    return {
        "extraction": extracted,
        "extraction_mode": extraction_mode,
        "database": {
            "duplicate": verdict["duplicate"],
            "meal_total": verdict["meal_total"],
            "meal_limit": 800,
            "composite_key": [extracted.get("vendor"), extracted.get("bill_number"), extracted.get("bill_date"), extracted.get("amount")],
        },
        "verdict": verdict,
        "baseline": {"extraction": baseline_result, "verdict": baseline_verdict},
    }


def evaluate_batch_claims(claims: list[dict[str, Any]], fast_offline: bool = False) -> dict[str, Any]:
    import os
    prev_key = os.environ.get("GROQ_API_KEY")
    if fast_offline:
        os.environ["GROQ_API_KEY"] = ""
    try:
        report = evaluate_module.evaluate_dataset(
            claims,
            policy_path=str(POLICY_FILE),
            output_csv=None,
            rag=get_active_rag(),
        )
    finally:
        if fast_offline:
            if prev_key is None:
                os.environ.pop("GROQ_API_KEY", None)
            else:
                os.environ["GROQ_API_KEY"] = prev_key
    enriched: list[dict[str, Any]] = []
    for item, pred in zip(claims, report["predictions"]):
        base = dict(item.get("claim", item))
        gold = item.get("label") or item.get("expected_decision") or item.get("decision")
        if gold:
            base["expected_decision"] = gold
        base["decision"] = pred["decision"]
        base["rule_number"] = pred["rule_number"]
        base["reason"] = pred["reason"]
        enriched.append(base)
    return {
        "total": report["total"],
        "labelled": report["labelled"],
        "correct": report["correct"],
        "accuracy": report["accuracy"],
        "error_buckets": report["error_buckets"],
        "claims": enriched,
    }


def _sanitize_doc(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        out[k] = str(v) if k == "_id" else v
    return out


def get_mongo_essentials() -> dict[str, Any]:
    import os
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    use_mock = os.environ.get("USE_MOCK_DB", "false").strip().lower() in {"1", "true", "yes"}
    db = db_queries.get_db(use_mock=use_mock)
    claims_count = db["claims"].count_documents({})
    audits_count = db["decision_audits"].count_documents({})
    indexes = list(db["claims"].index_information().keys())
    sample_claims = [_sanitize_doc(d) for d in db["claims"].find().sort("_id", -1).limit(3)]
    sample_audits = [_sanitize_doc(d) for d in db["decision_audits"].find().sort("_id", -1).limit(3)]
    explain_summary: dict[str, Any] = {}
    if not use_mock and claims_count > 0:
        try:
            exp = db["claims"].find({"employee_id": "E001"}).explain()
            stats = exp.get("executionStats", {})
            stage = exp.get("queryPlanner", {}).get("winningPlan", {}).get("inputStage", {}).get("stage") or exp.get("queryPlanner", {}).get("winningPlan", {}).get("stage")
            explain_summary = {
                "stage": stage or "unknown",
                "executionTimeMillis": stats.get("executionTimeMillis"),
                "totalDocsExamined": stats.get("totalDocsExamined"),
                "nReturned": stats.get("nReturned"),
            }
        except Exception as err:
            explain_summary = {"error": str(err)}
    return {
        "mode": "mongomock" if use_mock else "live",
        "database": db.name,
        "collections": {"claims": claims_count, "decision_audits": audits_count},
        "indexes": indexes,
        "explain_summary": explain_summary,
        "sample_claims": sample_claims,
        "sample_audits": sample_audits,
    }


class WorkbenchHandler(BaseHTTPRequestHandler):
    server_version = "ExpenseAuditWorkbench/1.0"

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/mongo-essentials":
            try:
                self._send_json(get_mongo_essentials())
            except Exception as error:
                self._send_json({"error": str(error)}, 500)
            return
        if path == "/api/dev-claims":
            try:
                dev_claims = load_dev_claims()
                batch = evaluate_batch_claims(dev_claims, fast_offline=True)
                self._send_json({
                    "claims": batch["claims"],
                    "policy": load_policy(),
                    "eval_summary": {
                        "total": batch["total"],
                        "labelled": batch["labelled"],
                        "correct": batch["correct"],
                        "accuracy": batch["accuracy"],
                        "error_buckets": batch["error_buckets"],
                    },
                })
            except (OSError, json.JSONDecodeError) as error:
                self._send_json({"error": str(error)}, 500)
            return
        if path in {"/", "/index.html"}:
            try:
                body = (STATIC_DIR / "index.html").read_bytes()
            except OSError:
                self.send_error(404, "Workbench HTML not found")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path not in {"/api/evaluate-live", "/api/evaluate-batch", "/api/upload-policy"}:
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            max_bytes = 5_000_000 if path in {"/api/evaluate-batch", "/api/upload-policy"} else 120_000
            if length <= 0 or length > max_bytes:
                self._send_json({"error": f"Request body must be between 1 byte and {max_bytes // 1000} KB."}, 413)
                return
            payload = json.loads(self.rfile.read(length))
            if path == "/api/upload-policy":
                self._send_json(upload_policy(payload))
            elif path == "/api/evaluate-batch":
                claims = payload.get("claims") if isinstance(payload, dict) else payload
                if not isinstance(claims, list):
                    raise ValueError("Expected a JSON list of claims or {'claims': [...]}.")
                self._send_json(evaluate_batch_claims(claims))
            else:
                self._send_json(evaluate_live(payload))
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            self._send_json({"error": f"Invalid evaluation request: {error}"}, 400)
        except Exception as error:
            self._send_json({"error": f"Evaluation failed: {error}"}, 500)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[workbench] {self.address_string()} {format % args}")


def main() -> None:
    port = int(__import__("os").environ.get("PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), WorkbenchHandler)
    print(f"Audit workbench: http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()