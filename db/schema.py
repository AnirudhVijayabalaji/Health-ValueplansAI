"""MongoDB collection schemas and validation constraints (Member 2).

Defines MongoDB $jsonSchema validators (equivalent to relational PK/FK and CHECK
constraints) plus Python-side validation so constraints are enforced consistently on
both real MongoDB servers and in-memory mongomock during unit tests.
"""

from __future__ import annotations

import re
from typing import Any

from pymongo.database import Database
from pymongo.errors import OperationFailure

ALLOWED_CATEGORIES: tuple[str, ...] = (
    "meal",
    "travel",
    "lodging",
    "hotel",
    "flight",
    "transport",
    "cab",
    "supplies",
    "communication",
    "other",
)

ALLOWED_DECISIONS: tuple[str, ...] = ("approve", "reject", "needs_more_info")
ALLOWED_CLAIM_STATUSES: tuple[str, ...] = ("pending", *ALLOWED_DECISIONS)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

EMPLOYEES_JSON_SCHEMA: dict[str, Any] = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["employee_id", "grade"],
        "properties": {
            "employee_id": {"bsonType": "string", "minLength": 1},
            "grade": {"bsonType": "string", "minLength": 1},
            "department": {"bsonType": ["string", "null"]},
        },
    }
}

CLAIMS_JSON_SCHEMA: dict[str, Any] = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": [
            "claim_id",
            "employee_id",
            "amount",
            "category",
            "bill_date",
            "pre_approved",
            "status",
        ],
        "properties": {
            "claim_id": {"bsonType": "string", "minLength": 1},
            "employee_id": {"bsonType": "string", "minLength": 1},
            "grade": {"bsonType": ["string", "null"]},
            "trip_purpose": {"bsonType": ["string", "null"]},
            "travel_dates": {
                "bsonType": ["object", "null"],
                "properties": {
                    "start": {"bsonType": ["string", "null"]},
                    "end": {"bsonType": ["string", "null"]},
                },
            },
            "vendor": {"bsonType": ["string", "null"]},
            "bill_date": {
                "bsonType": "string",
                "pattern": r"^\d{4}-\d{2}-\d{2}$",
            },
            "bill_number": {"bsonType": ["string", "null"]},
            "amount": {
                "bsonType": ["double", "int", "decimal"],
                "minimum": 0,
                "exclusiveMinimum": True,
            },
            "category": {
                "bsonType": "string",
                "enum": list(ALLOWED_CATEGORIES),
            },
            "gst_number": {"bsonType": ["string", "null"]},
            "missing_fields": {
                "bsonType": "array",
                "items": {"bsonType": "string"},
            },
            "raw_text": {"bsonType": ["string", "null"]},
            # Kickoff data-layer field: supports pre-approved exception/cap rules
            "pre_approved": {"bsonType": "bool"},
            "status": {
                "bsonType": "string",
                "enum": list(ALLOWED_CLAIM_STATUSES),
            },
        },
    }
}

DECISION_AUDITS_JSON_SCHEMA: dict[str, Any] = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["claim_id", "decision", "rule_number", "reason", "recorded_at"],
        "properties": {
            "claim_id": {"bsonType": "string", "minLength": 1},
            "decision": {
                "bsonType": "string",
                "enum": list(ALLOWED_DECISIONS),
            },
            "rule_number": {"bsonType": "string", "minLength": 1},
            "reason": {"bsonType": "string"},
            "sql_check_snapshot": {"bsonType": ["object", "null"]},
            "recorded_at": {"bsonType": "string", "minLength": 1},
        },
    }
}

COLLECTION_SCHEMAS: dict[str, dict[str, Any]] = {
    "employees": EMPLOYEES_JSON_SCHEMA,
    "claims": CLAIMS_JSON_SCHEMA,
    "decision_audits": DECISION_AUDITS_JSON_SCHEMA,
}


def validate_claim_document(doc: dict[str, Any]) -> dict[str, Any]:
    """Validate a claim document against CHECK-equivalent constraints.

    Mirrors CLAIMS_JSON_SCHEMA so constraint violations raise ValueError even
    when running against mongomock (which does not execute server $jsonSchema).
    """
    claim_id = doc.get("claim_id")
    if not isinstance(claim_id, str) or not claim_id.strip():
        raise ValueError("claim_id must be a non-empty string")

    employee_id = doc.get("employee_id")
    if not isinstance(employee_id, str) or not employee_id.strip():
        raise ValueError("employee_id must be a non-empty string")

    amount = doc.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount <= 0:
        raise ValueError("amount must be a positive number (> 0)")

    category = doc.get("category")
    if not isinstance(category, str) or category not in ALLOWED_CATEGORIES:
        raise ValueError(
            f"category must be one of {ALLOWED_CATEGORIES}, got {category!r}"
        )

    bill_date = doc.get("bill_date")
    if not isinstance(bill_date, str) or not _DATE_RE.match(bill_date):
        raise ValueError(f"bill_date must match YYYY-MM-DD, got {bill_date!r}")

    pre_approved = doc.get("pre_approved", False)
    if not isinstance(pre_approved, bool):
        raise ValueError("pre_approved must be a boolean")

    status = doc.get("status", "pending")
    if not isinstance(status, str) or status not in ALLOWED_CLAIM_STATUSES:
        raise ValueError(
            f"status must be one of {ALLOWED_CLAIM_STATUSES}, got {status!r}"
        )

    normalized = dict(doc)
    normalized["pre_approved"] = pre_approved
    normalized["status"] = status
    normalized.setdefault("missing_fields", [])
    return normalized


def validate_audit_document(doc: dict[str, Any]) -> dict[str, Any]:
    """Validate a decision audit record before persistence."""
    claim_id = doc.get("claim_id")
    if not isinstance(claim_id, str) or not claim_id.strip():
        raise ValueError("claim_id must be a non-empty string")

    decision = doc.get("decision")
    if not isinstance(decision, str) or decision not in ALLOWED_DECISIONS:
        raise ValueError(
            f"decision must be one of {ALLOWED_DECISIONS}, got {decision!r}"
        )

    rule_number = doc.get("rule_number")
    if not isinstance(rule_number, str) or not rule_number.strip():
        raise ValueError("rule_number must be a non-empty string")

    reason = doc.get("reason")
    if not isinstance(reason, str):
        raise ValueError("reason must be a string")

    recorded_at = doc.get("recorded_at")
    if not isinstance(recorded_at, str) or not recorded_at.strip():
        raise ValueError("recorded_at must be a non-empty ISO timestamp string")

    return dict(doc)


def _is_mock_db(db: Database) -> bool:
    return type(db.client).__module__.startswith("mongomock")


def apply_schema(db: Database) -> list[str]:
    """Create collections (if missing) and apply $jsonSchema validators on MongoDB."""
    existing = set(db.list_collection_names())
    applied: list[str] = []
    is_mock = _is_mock_db(db)

    for name, validator in COLLECTION_SCHEMAS.items():
        if name not in existing:
            if is_mock:
                db.create_collection(name)
            else:
                db.create_collection(
                    name,
                    validator=validator,
                    validationLevel="strict",
                    validationAction="error",
                )
        elif not is_mock:
            try:
                db.command(
                    {
                        "collMod": name,
                        "validator": validator,
                        "validationLevel": "strict",
                        "validationAction": "error",
                    }
                )
            except OperationFailure:
                # Fallback if collMod permissions are restricted on managed tiers
                pass
        applied.append(name)

    return applied
