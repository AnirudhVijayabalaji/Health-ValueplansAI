import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.rag_policy import PolicyRAG
from src.decide import decide_claim
from src.evaluate import evaluate_dataset


POLICY_PATH = str(ROOT / "policy" / "policy_v1.md")


def test_rag_retrieves_numbered_rules():
    rag = PolicyRAG(POLICY_PATH)
    results = rag.retrieve("daily meal cap 1500 lunch", top_k=2)
    assert len(results) == 2
    assert results[0]["rule_number"] == "Rule 2"


def test_sql_duplicate_override():
    claim = {
        "claim_id": "CLM-001",
        "amount": 500.0,
        "category": "Meals",
        "bill_number": "INV-100",
        "bill_date": "2026-12-01",
    }
    sql_check = {"is_duplicate": True, "duplicate_bill_id": "CLM-000", "daily_meal_total": 0.0, "prior_claims_count": 1}
    res = decide_claim(claim, sql_check, policy_path=POLICY_PATH)
    assert res["decision"] == "reject"
    assert res["rule_number"] == "Rule 1"


def test_daily_meal_cap_override():
    claim = {
        "claim_id": "CLM-002",
        "amount": 900.0,
        "category": "Team Dinner",
        "bill_number": "INV-101",
        "bill_date": "2026-12-01",
        "travel_dates": {"start": "2026-12-01", "end": "2026-12-05"},
    }
    sql_check = {"is_duplicate": False, "duplicate_bill_id": None, "daily_meal_total": 800.0, "prior_claims_count": 1}
    res = decide_claim(claim, sql_check, policy_path=POLICY_PATH)
    assert res["decision"] == "reject"
    assert res["rule_number"] == "Rule 2"


def test_missing_fields_needs_more_info():
    claim = {
        "claim_id": "CLM-003",
        "amount": 3200.0,
        "category": "Lodging",
        "bill_number": "HTL-22",
        "bill_date": "2026-12-02",
        "gst_number": None,
        "missing_fields": [],
    }
    sql_check = {"is_duplicate": False, "duplicate_bill_id": None, "daily_meal_total": 0.0, "prior_claims_count": 0}
    res = decide_claim(claim, sql_check, policy_path=POLICY_PATH)
    assert res["decision"] == "needs_more_info"
    assert res["rule_number"] == "Rule 3"


def test_unlabelled_dataset_pipeline(tmp_path):
    unlabelled_claims = [
        {
            "claim": {
                "claim_id": "U-1",
                "amount": 1200.0,
                "category": "Meals",
                "bill_number": "B-1",
                "bill_date": "2026-12-02",
                "travel_dates": {"start": "2026-12-01", "end": "2026-12-05"},
            },
            "sql_check": {"is_duplicate": False, "daily_meal_total": 0.0},
        },
        {
            "claim": {
                "claim_id": "U-2",
                "amount": 450.0,
                "category": "Bar & Alcohol",
                "bill_number": "B-2",
                "bill_date": "2026-12-02",
                "raw_text": "Lounge liquor bill",
            },
            "sql_check": {"is_duplicate": False, "daily_meal_total": 0.0},
        },
    ]
    out_csv = tmp_path / "predictions.csv"
    report = evaluate_dataset(unlabelled_claims, policy_path=POLICY_PATH, output_csv=out_csv)
    assert report["total"] == 2
    assert report["predictions"][0]["decision"] == "approve"
    assert report["predictions"][1]["decision"] == "reject"
    assert out_csv.exists()


def test_policy_rag_from_text():
    custom_policy = (
        "## Rule 1: Standard Meals\nMeals up to 800 INR allowed.\n\n"
        "## Rule 8: Kickoff Airport Cab\nAirport cabs require boarding pass.\n"
    )
    rag = PolicyRAG.from_text(custom_policy)
    assert "Rule 8" in rag.valid_rule_numbers()
    results = rag.retrieve("airport cab boarding pass", top_k=1)
    assert results[0]["rule_number"] == "Rule 8"
