"""
Generates 100 synthetic expense claims with edge cases for Health-ValueplansAI Track A.
Outputs:
- data/all_claims.json: List of claims
- data/raw_bills/: Directory with text bills
"""
import json
import random
import re
import string
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

SEED = 42
random.seed(SEED)

DATA_DIR = Path(__file__).parent
RAW_BILLS_DIR = DATA_DIR / "raw_bills"
RAW_BILLS_DIR.mkdir(exist_ok=True)

CATEGORIES = ["meal", "cab", "hotel", "train", "alcohol", "tobacco"]
GRADES = ["G1", "G2", "G3", "G4"]
VENDORS = ["Ola", "Uber", "Taj Hotel", "ITC", "IRCTC", "Barista", "Smokers' Den"]

EMPLOYEE_IDS = [f"E{str(i).zfill(3)}" for i in range(1, 21)]

# Helper functions
def random_gstin(valid=True):
    if valid:
        pan = ''.join(random.choices(string.ascii_uppercase, k=5))
        pan += ''.join(random.choices(string.digits, k=4))
        pan += random.choice(string.ascii_uppercase)
        return f"{random.randint(10,99)}{pan}{random.randint(1,9)}Z{random.randint(0,9)}"
    else:
        return ''.join(random.choices(string.ascii_uppercase+string.digits, k=random.choice([0,8,12,14,16])))

def is_valid_gstin(value):
    return bool(re.fullmatch(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9]Z[0-9]", value or ""))

def random_date(start, end):
    delta = end - start
    return start + timedelta(days=random.randint(0, delta.days))

def make_bill_text(claim):
    lines = [
        f"Bill Number: {claim['bill_number']}",
        f"Bill Date: {claim['bill_date']}",
        f"Vendor: {claim['vendor']}",
        f"Employee ID: {claim['employee_id']}",
        f"Amount: {claim['amount']}",
        f"Category: {claim['category']}",
        f"GSTIN: {claim.get('gst_number','')}",
        f"Items:"
    ]
    for item in claim.get('items', []):
        lines.append(f"  - {item['desc']}: {item['amt']}")
    return '\n'.join(lines)

claims = []
used_bills = set()

for i in range(100):
    claim_id = f"C{str(i+1).zfill(4)}"
    employee_id = f"E{i + 1:03d}" if i < 10 else random.choice(EMPLOYEE_IDS)
    grade = random.choice(GRADES)
    trip_purpose = random.choice(["Business", "Conference", "Training", "Client Meeting"])
    travel_start = datetime(2026, 12, 1)
    travel_end = datetime(2026, 12, 10)
    travel_dates = [travel_start.strftime("%Y-%m-%d"), travel_end.strftime("%Y-%m-%d")]
    vendor = random.choice(VENDORS)
    bill_date = random_date(travel_start, travel_end).strftime("%Y-%m-%d")
    bill_number = ''.join(random.choices(string.ascii_uppercase+string.digits, k=8))
    category = random.choice(CATEGORIES)
    amount = random.randint(200, 7000)
    gst_number = random_gstin(valid=(amount>=2500 and random.random()>0.2)) if category!="alcohol" else ""
    items = []
    # Edge cases
    if i < 10:
        # Valid meal claims used as the source for exact duplicates below.
        category = "meal"
        amount = random.randint(350, 750)
        gst_number = ""
    elif i < 15:
        # Five meals for one employee on one day exceed the daily cap in total.
        category = "meal"
        employee_id = "E999"
        bill_date = "2026-12-05"
        amount = 250
        gst_number = ""
    elif i < 20:
        # Exact duplicates of the first five valid claims.
        dup = claims[i - 15]
        employee_id = dup["employee_id"]
        vendor = dup["vendor"]
        bill_number = dup["bill_number"]
        bill_date = dup["bill_date"]
        amount = dup["amount"]
        category = dup["category"]
        gst_number = dup["gst_number"]
    elif i < 25:
        # Missing amounts
        amount = None
    elif i < 30:
        # Unclear dates
        bill_date = ""
    elif i < 35:
        # Invalid GSTINs on claims above the GSTIN threshold.
        category = "hotel"
        grade = "G3"
        amount = 4000
        gst_number = random_gstin(valid=False)
    elif i < 40:
        # Cab/hotel policy rejects
        if i < 38:
            category = "cab"
            vendor = "Random Taxi"
            amount = 900
            gst_number = ""
        else:
            category = "hotel"
            grade = "G1"
            amount = 4000
            gst_number = random_gstin(valid=True)
    elif i < 45:
        # Alcohol items
        category = "alcohol"
        amount = 1000
        gst_number = ""
    elif i < 50:
        # Math mismatches
        category = "hotel"
        grade = "G3"
        items = [
            {"desc": "Room", "amt": 2000},
            {"desc": "Food", "amt": 1000}
        ]
        amount = 3500
        gst_number = random_gstin(valid=True)
    else:
        # Keep the remaining claims policy-compliant for positive examples.
        employee_id = random.choice(EMPLOYEE_IDS[10:])
        category = random.choice(["meal", "cab", "hotel"])
        if category == "meal":
            amount = random.randint(300, 750)
            gst_number = ""
        elif category == "cab":
            vendor = random.choice(["Ola", "Uber"])
            amount = random.randint(500, 2400)
            gst_number = ""
        else:
            grade = random.choice(["G1", "G2", "G3", "G4"])
            cap = 3500 if grade in {"G1", "G2"} else 5500
            amount = random.randint(2000, cap)
            gst_number = random_gstin(valid=True) if amount >= 2500 else ""
    # Compose claim
    claim = {
        "claim_id": claim_id,
        "employee_id": employee_id,
        "grade": grade,
        "trip_purpose": trip_purpose,
        "travel_dates": travel_dates,
        "vendor": vendor,
        "bill_date": bill_date,
        "bill_number": bill_number,
        "amount": amount,
        "category": category,
        "gst_number": gst_number,
        "items": items,
        "raw_text": ""
    }
    # Save bill text
    bill_path = RAW_BILLS_DIR / f"{claim_id}.txt"
    claim['raw_text'] = make_bill_text(claim)
    with open(bill_path, "w", encoding="utf-8") as f:
        f.write(claim['raw_text'])
    # Track used bills for duplicates
    used_bills.add((employee_id, bill_number, bill_date, amount))
    claims.append(claim)

# Label each claim against the policy, keeping the first failing rule as ground truth.
meal_totals = defaultdict(int)
counted_meal_bills = set()
for claim in claims:
    if claim["category"] == "meal" and claim["amount"] is not None and claim["bill_date"]:
        meal_bill_key = (
            claim["employee_id"],
            claim["bill_number"],
            claim["bill_date"],
            claim["amount"],
        )
        if meal_bill_key not in counted_meal_bills:
            meal_totals[(claim["employee_id"], claim["bill_date"])] += claim["amount"]
            counted_meal_bills.add(meal_bill_key)

seen_bills = set()
for claim in claims:
    amount = claim["amount"]
    category = claim["category"]
    bill_date = claim["bill_date"]
    bill_key = (claim["employee_id"], claim["bill_number"], bill_date, amount)
    is_duplicate = bill_key in seen_bills
    seen_bills.add(bill_key)

    if amount is None or not bill_date:
        decision, rule_number = "needs_more_info", "R1"
    elif category in {"alcohol", "tobacco"}:
        decision, rule_number = "reject", "R4"
    elif is_duplicate:
        decision, rule_number = "reject", "R2"
    elif category == "meal" and meal_totals[(claim["employee_id"], bill_date)] > 800:
        decision, rule_number = "reject", "R3"
    elif category == "cab" and claim["vendor"] not in {"Ola", "Uber"}:
        decision, rule_number = "reject", "R5"
    elif category == "hotel" and amount > (3500 if claim["grade"] in {"G1", "G2"} else 5500):
        decision, rule_number = "reject", "R6"
    elif amount >= 2500 and not is_valid_gstin(claim["gst_number"]):
        decision, rule_number = "reject", "R8"
    elif claim["items"] and sum(item["amt"] for item in claim["items"]) != amount:
        decision, rule_number = "reject", "R10"
    else:
        decision, rule_number = "approve", "R1"

    claim["decision"] = decision
    claim["rule_number"] = rule_number

with open(DATA_DIR / "all_claims.json", "w", encoding="utf-8") as f:
    json.dump(claims, f, indent=2)

print(f"Generated {len(claims)} claims and bills in {RAW_BILLS_DIR}")
