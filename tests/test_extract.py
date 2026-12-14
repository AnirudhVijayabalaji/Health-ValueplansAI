"""
Pytest suite for src/extract.py (mocking LLM calls, split leak guard).
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
import pytest
import extract

RAW_BILLS = Path("data/raw_bills")
DEV_JSON = Path("data/dev.json")

@pytest.fixture(scope="module")
def dev_claims():
    import json
    with open(DEV_JSON, "r", encoding="utf-8") as f:
        return json.load(f)

@pytest.mark.parametrize("claim", range(10))
def test_extract_regex(dev_claims, claim, monkeypatch):
    # Force regex fallback
    monkeypatch.setattr(extract, "genai", None)
    claim_id = dev_claims[claim]["claim_id"]
    txt_path = RAW_BILLS / f"{claim_id}.txt"
    result = extract.extract_claim_from_txt(str(txt_path), claim_id)
    assert result.claim_id == claim_id
    assert result.raw_text
    # Check needs_more_info logic
    amt = result.amount
    gstin = result.gst_number
    if (
        not amt
        or not result.bill_date
        or (amt and amt >= 2500 and (not gstin or len(str(gstin)) != 15))
    ):
        assert result.needs_more_info
    else:
        assert not result.needs_more_info

@pytest.mark.parametrize("claim", range(10))
def test_extract_llm_mock(dev_claims, claim, monkeypatch):
    claim_id = dev_claims[claim]["claim_id"]
    response_text = json.dumps({
        "claim_id": claim_id,
        "employee_id": "E001",
        "grade": "G1",
        "trip_purpose": "Business",
        "travel_dates": ["2026-12-01", "2026-12-10"],
        "vendor": "Ola",
        "bill_date": "2026-12-01",
        "bill_number": "ABCD1234",
        "amount": 1000,
        "category": "meal",
        "gst_number": "12ABCDE1234F1Z5",
        "missing_fields": [],
        "needs_more_info": False,
    })
    response = SimpleNamespace(
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(parts=[SimpleNamespace(text=response_text)])
            )
        ]
    )
    model = SimpleNamespace(generate_content=lambda *args, **kwargs: response)
    mock_genai = SimpleNamespace(
        configure=lambda **kwargs: None,
        GenerativeModel=lambda *args, **kwargs: model,
    )
    monkeypatch.setattr(extract, "genai", mock_genai)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    txt_path = RAW_BILLS / f"{claim_id}.txt"
    result = extract.extract_claim_from_txt(str(txt_path), claim_id)
    assert result.claim_id == claim_id
    assert not result.needs_more_info


def test_split_leak_guard():
    with open("data/dev.json", "r", encoding="utf-8") as f:
        dev_claims = json.load(f)
    with open("data/sealed_test.json", "r", encoding="utf-8") as f:
        test_claims = json.load(f)
    with open("data/sealed_test_labels.json", "r", encoding="utf-8") as f:
        test_labels = json.load(f)

    assert len(dev_claims) == 70
    assert len(test_claims) == 30
    dev_ids = {claim["claim_id"] for claim in dev_claims}
    test_ids = {claim["claim_id"] for claim in test_claims}
    assert dev_ids.isdisjoint(test_ids)
    assert {label["claim_id"] for label in test_labels} == test_ids
    assert all(label["decision"] in {"approve", "reject", "needs_more_info"} for label in test_labels)
    assert all(label["rule_number"] in {f"R{number}" for number in range(1, 11)} for label in test_labels)
    assert all("decision" not in claim and "rule_number" not in claim for claim in test_claims)


def test_generated_edge_case_labels():
    with open("data/all_claims.json", "r", encoding="utf-8") as f:
        claims = json.load(f)

    expected_groups = [
        (0, 10, "approve", "R1"),
        (10, 15, "reject", "R3"),
        (15, 20, "reject", "R2"),
        (20, 30, "needs_more_info", "R1"),
        (30, 35, "reject", "R8"),
        (35, 38, "reject", "R5"),
        (38, 40, "reject", "R6"),
        (40, 45, "reject", "R4"),
        (45, 50, "reject", "R10"),
    ]
    for start, end, decision, rule_number in expected_groups:
        assert all(
            claim["decision"] == decision and claim["rule_number"] == rule_number
            for claim in claims[start:end]
        )
