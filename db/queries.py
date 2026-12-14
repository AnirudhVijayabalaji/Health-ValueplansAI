"""MongoDB data access, duplicate check, meal-cap aggregation, and audit log (Member 2).

Implements the frozen integration contracts:
    extract_claim() -> check_and_record_bill() -> decide_claim() -> save_decision_audit()
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Literal

import mongomock
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, OperationFailure

from db.indexes import ensure_indexes
from db.schema import (
    ALLOWED_CATEGORIES,
    apply_schema,
    validate_audit_document,
    validate_claim_document,
)

load_dotenv()

_MOCK_CLIENT: mongomock.MongoClient | None = None
_REAL_CLIENT: MongoClient | None = None

_CATEGORY_ALIASES: dict[str, str] = {
    "meals": "meal",
    "food": "meal",
    "dining": "meal",
    "airfare": "flight",
    "taxi": "cab",
    "accommodation": "lodging",
}


class TravelDates(BaseModel):
    start: str | None = None
    end: str | None = None


class ExtractedClaim(BaseModel):
    """Frozen M1 -> M2/M3 integration contract."""

    claim_id: str
    employee_id: str
    grade: str | None = None
    trip_purpose: str | None = None
    travel_dates: TravelDates | None = None
    vendor: str | None = None
    bill_date: str | None = None
    bill_number: str | None = None
    amount: float | None = None
    category: str | None = None
    gst_number: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    raw_text: str = ""
    # Kickoff data-layer extension field (defaults to False for backward compatibility)
    pre_approved: bool = False


class SqlCheckResult(BaseModel):
    """Frozen M2 -> M3 integration contract (kept named SqlCheckResult per spec)."""

    is_duplicate: bool
    duplicate_bill_id: str | None = None
    daily_meal_total: float
    prior_claims_count: int


class DecisionResult(BaseModel):
    """Frozen M3 -> M2 integration contract."""

    claim_id: str
    decision: Literal["approve", "reject", "needs_more_info"]
    rule_number: str
    reason: str


def _env_truthy(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def get_client(use_mock: bool | None = None) -> MongoClient | mongomock.MongoClient:
    """Return a cached PyMongo or mongomock client based on environment config."""
    global _MOCK_CLIENT, _REAL_CLIENT
    mock_mode = _env_truthy("USE_MOCK_DB") if use_mock is None else use_mock

    if mock_mode:
        if _MOCK_CLIENT is None:
            _MOCK_CLIENT = mongomock.MongoClient()
        return _MOCK_CLIENT

    uri = os.getenv("MONGO_URI", "mongodb://localhost:27017")
    if _REAL_CLIENT is None:
        _REAL_CLIENT = MongoClient(uri, serverSelectionTimeoutMS=3000)
    return _REAL_CLIENT


def get_db(
    db_name: str | None = None,
    use_mock: bool | None = None,
    ensure_setup: bool = True,
) -> Database:
    """Return the configured MongoDB database, optionally ensuring schema & indexes."""
    client = get_client(use_mock=use_mock)
    target_name = db_name or os.getenv("MONGO_DB", "expense_claims")
    db = client[target_name]
    if ensure_setup:
        init_db(db)
    return db


def init_db(db: Database) -> None:
    """Idempotently apply collection validators and indexes."""
    apply_schema(db)
    ensure_indexes(db)


def normalize_category(category: str | None) -> str | None:
    if category is None:
        return None
    cleaned = category.strip().lower()
    mapped = _CATEGORY_ALIASES.get(cleaned, cleaned)
    return mapped


def build_daily_meal_window_pipeline(employee_id: str, bill_date: str) -> list[dict[str, Any]]:
    """Return a MongoDB 5.0+ $setWindowFields pipeline equivalent to SQL SUM() OVER."""
    return [
        {"$match": {"employee_id": employee_id, "bill_date": bill_date, "category": "meal"}},
        {
            "$setWindowFields": {
                "partitionBy": {"employee_id": "$employee_id", "bill_date": "$bill_date"},
                "output": {"daily_meal_total": {"$sum": "$amount"}},
            }
        },
        {"$project": {"_id": 0, "claim_id": 1, "daily_meal_total": 1}},
    ]


def compute_daily_meal_total(db: Database, employee_id: str, bill_date: str | None) -> float:
    """Compute total meal claims for an employee on a given bill_date."""
    if not employee_id or not bill_date:
        return 0.0
    pipeline = [
        {"$match": {"employee_id": employee_id, "bill_date": bill_date, "category": "meal"}},
        {
            "$group": {
                "_id": {"employee_id": "$employee_id", "bill_date": "$bill_date"},
                "daily_meal_total": {"$sum": "$amount"},
            }
        },
    ]
    rows = list(db["claims"].aggregate(pipeline))
    if not rows:
        return 0.0
    return round(float(rows[0]["daily_meal_total"]), 2)


def _find_duplicate_bill(
    db: Database,
    vendor: str | None,
    bill_number: str | None,
    bill_date: str | None,
    exclude_claim_id: str,
) -> dict[str, Any] | None:
    if not vendor or not bill_number or not bill_date:
        return None
    return db["claims"].find_one(
        {
            "vendor": vendor,
            "bill_number": bill_number,
            "bill_date": bill_date,
            "claim_id": {"$ne": exclude_claim_id},
        },
        {"_id": 0, "claim_id": 1},
    )


def _ensure_employee(db: Database, employee_id: str, grade: str | None) -> None:
    db["employees"].update_one(
        {"employee_id": employee_id},
        {"$setOnInsert": {"employee_id": employee_id, "grade": grade or "UNKNOWN"}},
        upsert=True,
    )


def check_and_record_bill(
    claim: ExtractedClaim | dict[str, Any],
    db: Database | None = None,
) -> SqlCheckResult:
    """Check duplicate bills, record valid claims, and compute meal-cap metrics.

    Frozen contract: M1 (extract.py) / M2 (api.py) -> M2 (queries.py) -> M3 (decide.py).
    """
    target_db = db if db is not None else get_db()
    parsed = claim if isinstance(claim, ExtractedClaim) else ExtractedClaim.model_validate(claim)

    norm_category = normalize_category(parsed.category)
    norm_vendor = parsed.vendor.strip() if isinstance(parsed.vendor, str) and parsed.vendor.strip() else None
    norm_bill_num = (
        parsed.bill_number.strip()
        if isinstance(parsed.bill_number, str) and parsed.bill_number.strip()
        else None
    )

    prior_claims_count = target_db["claims"].count_documents(
        {"employee_id": parsed.employee_id, "claim_id": {"$ne": parsed.claim_id}}
    )

    # Reject explicitly non-positive amounts via schema validation
    if parsed.amount is not None and parsed.amount <= 0:
        raise ValueError("amount must be a positive number (> 0)")

    # If essential billing fields are missing (messy claim -> needs_more_info),
    # still check duplicates & current meal total without inserting an incomplete bill.
    if parsed.amount is None or parsed.bill_date is None or norm_category is None:
        dup = _find_duplicate_bill(
            target_db, norm_vendor, norm_bill_num, parsed.bill_date, parsed.claim_id
        )
        daily_total = compute_daily_meal_total(target_db, parsed.employee_id, parsed.bill_date)
        return SqlCheckResult(
            is_duplicate=dup is not None,
            duplicate_bill_id=dup["claim_id"] if dup else None,
            daily_meal_total=daily_total,
            prior_claims_count=prior_claims_count,
        )

    if norm_category not in ALLOWED_CATEGORIES:
        raise ValueError(
            f"category must be one of {ALLOWED_CATEGORIES}, got {parsed.category!r}"
        )

    _ensure_employee(target_db, parsed.employee_id, parsed.grade)

    doc: dict[str, Any] = {
        "claim_id": parsed.claim_id,
        "employee_id": parsed.employee_id,
        "grade": parsed.grade,
        "trip_purpose": parsed.trip_purpose,
        "travel_dates": parsed.travel_dates.model_dump() if parsed.travel_dates else None,
        "vendor": norm_vendor,
        "bill_date": parsed.bill_date,
        "bill_number": norm_bill_num,
        "amount": float(parsed.amount),
        "category": norm_category,
        "gst_number": parsed.gst_number,
        "missing_fields": list(parsed.missing_fields),
        "raw_text": parsed.raw_text,
        "pre_approved": parsed.pre_approved,
        "status": "pending",
    }
    validated = validate_claim_document(doc)

    is_duplicate = False
    duplicate_bill_id: str | None = None

    try:
        target_db["claims"].insert_one(validated)
    except DuplicateKeyError:
        dup = _find_duplicate_bill(
            target_db, norm_vendor, norm_bill_num, parsed.bill_date, parsed.claim_id
        )
        if dup is not None:
            is_duplicate = True
            duplicate_bill_id = dup["claim_id"]
        else:
            # Same claim_id re-evaluated: check if another claim owns this bill
            existing_same = target_db["claims"].find_one(
                {"claim_id": parsed.claim_id}, {"_id": 0, "claim_id": 1}
            )
            if existing_same is None:
                raise

    daily_meal_total = compute_daily_meal_total(target_db, parsed.employee_id, parsed.bill_date)

    return SqlCheckResult(
        is_duplicate=is_duplicate,
        duplicate_bill_id=duplicate_bill_id,
        daily_meal_total=daily_meal_total,
        prior_claims_count=prior_claims_count,
    )


def _supports_transactions(db: Database) -> bool:
    """Return True only if connected to a real MongoDB replica set or mongos."""
    if type(db.client).__module__.startswith("mongomock"):
        return False
    try:
        hello = db.client.admin.command("hello")
        return bool(hello.get("setName") or hello.get("msg") == "isdbgrid")
    except OperationFailure:
        return False


def save_decision_audit(
    decision: DecisionResult | dict[str, Any],
    check_result: SqlCheckResult | dict[str, Any] | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Atomically record the claim decision in decision_audits and update claims.status."""
    target_db = db if db is not None else get_db()
    parsed = (
        decision
        if isinstance(decision, DecisionResult)
        else DecisionResult.model_validate(decision)
    )

    snapshot: dict[str, Any] | None = None
    if check_result is not None:
        snapshot = (
            check_result.model_dump()
            if isinstance(check_result, SqlCheckResult)
            else dict(check_result)
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    audit_doc = validate_audit_document(
        {
            "claim_id": parsed.claim_id,
            "decision": parsed.decision,
            "rule_number": parsed.rule_number,
            "reason": parsed.reason,
            "sql_check_snapshot": snapshot,
            "recorded_at": now_iso,
        }
    )

    def _write_ops(session: Any = None) -> None:
        kwargs = {"session": session} if session is not None else {}
        target_db["decision_audits"].replace_one(
            {"claim_id": parsed.claim_id},
            audit_doc,
            upsert=True,
            **kwargs,
        )
        target_db["claims"].update_one(
            {"claim_id": parsed.claim_id},
            {
                "$set": {
                    "status": parsed.decision,
                    "rule_number": parsed.rule_number,
                    "reason": parsed.reason,
                    "decided_at": now_iso,
                }
            },
            **kwargs,
        )

    if _supports_transactions(target_db):
        with target_db.client.start_session() as session:
            with session.start_transaction():
                _write_ops(session=session)
    else:
        _write_ops(session=None)

    return dict(audit_doc)


def bulk_load_history(
    records: list[dict[str, Any]],
    db: Database | None = None,
    batch_size: int = 2000,
) -> int:
    """Batch-insert historical claim documents into MongoDB (used for 50k history seed)."""
    target_db = db if db is not None else get_db()
    inserted_total = 0
    for start in range(0, len(records), batch_size):
        batch = [validate_claim_document(r) for r in records[start : start + batch_size]]
        if not batch:
            continue
        res = target_db["claims"].insert_many(batch, ordered=False)
        inserted_total += len(res.inserted_ids)
    return inserted_total
