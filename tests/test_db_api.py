"""Tests for MongoDB schema constraints, queries, duplicate index, and FastAPI endpoints (M2)."""

from __future__ import annotations

import mongomock
import pytest
from fastapi.testclient import TestClient

from db.benchmark_plans import run_benchmark
from db.indexes import ensure_indexes
from db.queries import (
    DecisionResult,
    ExtractedClaim,
    SqlCheckResult,
    bulk_load_history,
    check_and_record_bill,
    save_decision_audit,
)
from db.schema import apply_schema, validate_audit_document, validate_claim_document
from src import api


@pytest.fixture()
def mock_db():
    client = mongomock.MongoClient()
    db = client["expense_claims_test"]
    apply_schema(db)
    ensure_indexes(db)
    return db


@pytest.fixture()
def api_client(mock_db):
    api.app.dependency_overrides[api.get_database] = lambda: mock_db
    with TestClient(api.app) as client:
        yield client
    api.app.dependency_overrides.clear()


def _make_claim(**overrides) -> dict:
    base = {
        "claim_id": "CLM-001",
        "employee_id": "EMP-101",
        "grade": "L3",
        "trip_purpose": "Client workshop",
        "travel_dates": {"start": "2026-04-10", "end": "2026-04-12"},
        "vendor": "Cafe Coffee Day",
        "bill_date": "2026-04-10",
        "bill_number": "INV-9001",
        "amount": 450.0,
        "category": "meal",
        "gst_number": "29ABCDE1234F1Z5",
        "missing_fields": [],
        "raw_text": "Cafe Coffee Day Rs 450",
        "pre_approved": False,
    }
    base.update(overrides)
    return base


def test_schema_constraints_reject_invalid_values():
    with pytest.raises(ValueError, match="amount"):
        validate_claim_document(_make_claim(amount=0))

    with pytest.raises(ValueError, match="amount"):
        validate_claim_document(_make_claim(amount=-25.0))

    with pytest.raises(ValueError, match="category"):
        validate_claim_document(_make_claim(category="crypto"))

    with pytest.raises(ValueError, match="bill_date"):
        validate_claim_document(_make_claim(bill_date="10-04-2026"))

    with pytest.raises(ValueError, match="decision"):
        validate_audit_document(
            {
                "claim_id": "CLM-001",
                "decision": "maybe",
                "rule_number": "R1",
                "reason": "test",
                "recorded_at": "2026-04-10T10:00:00Z",
            }
        )


def test_duplicate_bill_unique_index_and_null_bill_handling(mock_db):
    first = check_and_record_bill(_make_claim(claim_id="CLM-001"), db=mock_db)
    assert first.is_duplicate is False
    assert first.duplicate_bill_id is None
    assert first.daily_meal_total == 450.0
    assert first.prior_claims_count == 0

    # Same vendor + bill_number + bill_date under a different claim_id triggers DuplicateKeyError
    dup = check_and_record_bill(
        _make_claim(claim_id="CLM-002", employee_id="EMP-202", amount=450.0),
        db=mock_db,
    )
    assert dup.is_duplicate is True
    assert dup.duplicate_bill_id == "CLM-001"
    assert mock_db["claims"].count_documents({}) == 1

    # Partial unique index allows multiple claims when bill_number is None/missing
    null1 = check_and_record_bill(
        _make_claim(claim_id="CLM-003", bill_number=None, amount=120.0),
        db=mock_db,
    )
    null2 = check_and_record_bill(
        _make_claim(claim_id="CLM-004", bill_number="", amount=130.0),
        db=mock_db,
    )
    assert null1.is_duplicate is False
    assert null2.is_duplicate is False
    assert mock_db["claims"].count_documents({}) == 3


def test_daily_meal_cap_aggregation_and_prior_count(mock_db):
    check_and_record_bill(
        _make_claim(claim_id="M1", bill_number="B1", amount=600.0, category="meal"),
        db=mock_db,
    )
    # Non-meal claim on same day should not inflate daily_meal_total
    check_and_record_bill(
        _make_claim(claim_id="T1", bill_number="B2", amount=2500.0, category="travel"),
        db=mock_db,
    )
    # Meal on a different date should not inflate 2026-04-10 meal total
    check_and_record_bill(
        _make_claim(
            claim_id="M2",
            bill_number="B3",
            bill_date="2026-04-11",
            amount=800.0,
            category="meal",
        ),
        db=mock_db,
    )

    res = check_and_record_bill(
        _make_claim(claim_id="M3", bill_number="B4", amount=950.0, category="meal"),
        db=mock_db,
    )
    assert res.daily_meal_total == 1550.0
    assert res.prior_claims_count == 3


def test_missing_fields_bill_not_inserted_as_corrupt(mock_db):
    messy = _make_claim(
        claim_id="CLM-MESSY-1",
        amount=None,
        bill_number=None,
        missing_fields=["amount", "bill_number"],
    )
    res = check_and_record_bill(messy, db=mock_db)
    assert res.is_duplicate is False
    assert res.daily_meal_total == 0.0
    assert mock_db["claims"].count_documents({"claim_id": "CLM-MESSY-1"}) == 0


def test_save_decision_audit_updates_claim_and_audit(mock_db):
    check_res = check_and_record_bill(_make_claim(claim_id="CLM-AUD-1"), db=mock_db)
    decision = DecisionResult(
        claim_id="CLM-AUD-1",
        decision="approve",
        rule_number="RULE-1.2",
        reason="Within daily meal cap.",
    )
    audit = save_decision_audit(decision, check_result=check_res, db=mock_db)
    assert audit["decision"] == "approve"
    assert audit["sql_check_snapshot"]["daily_meal_total"] == 450.0

    claim_doc = mock_db["claims"].find_one({"claim_id": "CLM-AUD-1"})
    assert claim_doc["status"] == "approve"
    assert claim_doc["rule_number"] == "RULE-1.2"


def test_api_health_and_version(api_client):
    health = api_client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["db_backend"] == "mongomock"
    assert body["db_connected"] is True

    ver = api_client.get("/version")
    assert ver.status_code == 200
    vbody = ver.json()
    assert vbody["service"] == "expense-claim-checker"
    assert "git_sha" in vbody and vbody["git_sha"]
    assert "llm_model" in vbody and vbody["llm_model"]


def test_api_evaluate_end_to_end_and_overrides(api_client, mock_db):
    # 1. Approve first meal claim
    r1 = api_client.post("/evaluate", json={"claim": _make_claim(claim_id="API-1", bill_number="A1", amount=900.0)})
    assert r1.status_code == 200
    assert r1.json()["decision"] == "approve"

    # 2. Duplicate bill rejected
    r2 = api_client.post("/evaluate", json={"claim": _make_claim(claim_id="API-2", bill_number="A1", amount=900.0)})
    assert r2.status_code == 200
    assert r2.json()["decision"] == "reject"
    assert r2.json()["sql_check"]["is_duplicate"] is True

    # 3. Exceeding daily meal cap (900 + 800 = 1700 > 1500) rejected
    r3 = api_client.post("/evaluate", json={"claim": _make_claim(claim_id="API-3", bill_number="A3", amount=800.0)})
    assert r3.status_code == 200
    assert r3.json()["decision"] == "reject"
    assert r3.json()["sql_check"]["daily_meal_total"] == 1700.0

    # 4. Kickoff field pre_approved=True overrides meal cap
    r4 = api_client.post(
        "/evaluate",
        json={"claim": _make_claim(claim_id="API-4", bill_number="A4", amount=500.0, pre_approved=True)},
    )
    assert r4.status_code == 200
    assert r4.json()["decision"] == "approve"

    # 5. Missing fields -> needs_more_info
    r5 = api_client.post(
        "/evaluate",
        json={"claim": _make_claim(claim_id="API-5", amount=None, missing_fields=["amount"])},
    )
    assert r5.status_code == 200
    assert r5.json()["decision"] == "needs_more_info"

    # 6. Invalid negative amount -> 422
    r6 = api_client.post("/evaluate", json={"claim": _make_claim(claim_id="API-6", amount=-10.0)})
    assert r6.status_code == 422


def test_api_evaluate_with_injected_m1_m3_contracts(api_client, monkeypatch):
    def fake_extract(raw_text: str, claim_id: str | None = None) -> ExtractedClaim:
        return ExtractedClaim(
            claim_id=claim_id or "RAW-1",
            employee_id="EMP-777",
            vendor="Metro",
            bill_date="2026-04-10",
            bill_number="M-100",
            amount=200.0,
            category="transport",
            raw_text=raw_text,
        )

    def fake_decide(extracted: ExtractedClaim, sql_check: SqlCheckResult) -> DecisionResult:
        return DecisionResult(
            claim_id=extracted.claim_id,
            decision="approve",
            rule_number="RULE-M3-TEST",
            reason=f"Approved via M3 hook (prior={sql_check.prior_claims_count})",
        )

    monkeypatch.setattr(api, "_load_extractor", lambda: fake_extract)
    monkeypatch.setattr(api, "_load_decider", lambda: fake_decide)

    resp = api_client.post("/evaluate", json={"raw_text": "Metro receipt Rs 200", "claim_id": "RAW-1"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["claim_id"] == "RAW-1"
    assert data["decision"] == "approve"
    assert data["rule_number"] == "RULE-M3-TEST"
    assert data["decider_mode"] == "m3_decide"


def test_bulk_load_and_benchmark_smoke(mock_db):
    report = run_benchmark(db=mock_db, n_rows=500, use_mock=True)
    assert report["rows"] == 500
    assert report["backend"] == "mongomock"
    assert "duplicate_bill_lookup" in report["before_indexing"]
    assert "daily_meal_aggregation" in report["after_indexing"]
    assert mock_db["claims"].count_documents({}) == 500
