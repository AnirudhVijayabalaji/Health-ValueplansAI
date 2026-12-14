"""MongoDB data layer package for Expense Claim Checker (Member 2)."""

from db.indexes import ensure_indexes, drop_secondary_indexes
from db.queries import (
    DecisionResult,
    ExtractedClaim,
    SqlCheckResult,
    bulk_load_history,
    check_and_record_bill,
    get_client,
    get_db,
    save_decision_audit,
)
from db.schema import (
    ALLOWED_CATEGORIES,
    ALLOWED_DECISIONS,
    apply_schema,
    validate_audit_document,
    validate_claim_document,
)

__all__ = [
    "ALLOWED_CATEGORIES",
    "ALLOWED_DECISIONS",
    "DecisionResult",
    "ExtractedClaim",
    "SqlCheckResult",
    "apply_schema",
    "bulk_load_history",
    "check_and_record_bill",
    "drop_secondary_indexes",
    "ensure_indexes",
    "get_client",
    "get_db",
    "save_decision_audit",
    "validate_audit_document",
    "validate_claim_document",
]
