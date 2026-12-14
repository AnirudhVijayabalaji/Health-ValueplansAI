"""MongoDB index definitions for duplicate prevention and hot queries (Member 2)."""

from __future__ import annotations

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database


def ensure_indexes(db: Database) -> dict[str, list[str]]:
    """Create all primary, unique duplicate-bill, and hot-query compound indexes.

    Returns a mapping of collection name to created index names.
    """
    created: dict[str, list[str]] = {}

    # employees: unique employee_id lookup
    emp_indexes = [
        db["employees"].create_index(
            [("employee_id", ASCENDING)],
            name="idx_employees_employee_id_unique",
            unique=True,
        )
    ]
    created["employees"] = emp_indexes

    # claims:
    # 1. Unique claim_id (primary business key)
    # 2. Unique composite duplicate-bill index on (vendor, bill_number, bill_date)
    #    scoped via partialFilterExpression so bills missing a bill_number do not collide.
    # 3. Compound hot-query index for daily meal-cap aggregation & prior-claims lookup
    # 4. Status + date index for audit/operations reporting
    claim_indexes = [
        db["claims"].create_index(
            [("claim_id", ASCENDING)],
            name="idx_claims_claim_id_unique",
            unique=True,
        ),
        db["claims"].create_index(
            [("vendor", ASCENDING), ("bill_number", ASCENDING), ("bill_date", ASCENDING)],
            name="idx_claims_unique_duplicate_bill",
            unique=True,
            partialFilterExpression={"bill_number": {"$gt": ""}},
        ),
        db["claims"].create_index(
            [("employee_id", ASCENDING), ("bill_date", ASCENDING), ("category", ASCENDING)],
            name="idx_claims_emp_date_cat",
        ),
        db["claims"].create_index(
            [("status", ASCENDING), ("bill_date", DESCENDING)],
            name="idx_claims_status_date",
        ),
    ]
    created["claims"] = claim_indexes

    # decision_audits: one audit record per claim_id + decision reporting index
    audit_indexes = [
        db["decision_audits"].create_index(
            [("claim_id", ASCENDING)],
            name="idx_audits_claim_id_unique",
            unique=True,
        ),
        db["decision_audits"].create_index(
            [("decision", ASCENDING), ("recorded_at", DESCENDING)],
            name="idx_audits_decision_recorded",
        ),
    ]
    created["decision_audits"] = audit_indexes

    return created


def drop_secondary_indexes(db: Database, collection_name: str = "claims") -> None:
    """Drop all non-_id indexes on a collection (used for before-indexing benchmarks)."""
    db[collection_name].drop_indexes()
