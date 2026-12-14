"""
Non-LLM regex/keyword baseline extractor for Health-ValueplansAI Track A.
"""
import re
from pathlib import Path
from typing import List, Optional
from pydantic import BaseModel, Field

class ExtractedClaim(BaseModel):
    claim_id: str
    employee_id: str
    grade: str
    trip_purpose: str
    travel_dates: List[str]
    vendor: str
    bill_date: str
    bill_number: str
    amount: Optional[float]
    category: str
    gst_number: Optional[str]
    missing_fields: List[str] = Field(default_factory=list)
    raw_text: str
    needs_more_info: bool = False

def baseline_extract(raw_text: str, claim_id: str) -> ExtractedClaim:
    def search(pattern, text, group=1):
        m = re.search(pattern, text, re.IGNORECASE)
        return m.group(group).strip() if m else None
    fields = {
        "claim_id": claim_id,
        "employee_id": search(r"Employee ID: ([A-Z0-9]+)", raw_text) or "",
        "grade": search(r"Grade: ([A-Z0-9]+)", raw_text) or "",
        "trip_purpose": search(r"Purpose: ([\w ]+)", raw_text) or "",
        "travel_dates": re.findall(r"Travel Date[s]?: ([0-9\-]+)", raw_text) or [],
        "vendor": search(r"Vendor: ([\w' ]+)", raw_text) or "",
        "bill_date": search(r"Bill Date: ([0-9\-]+)", raw_text) or "",
        "bill_number": search(r"Bill Number: ([A-Z0-9]+)", raw_text) or "",
        "amount": None,
        "category": search(r"Category: ([\w]+)", raw_text) or "",
        "gst_number": search(r"GSTIN: ([A-Z0-9]+)", raw_text),
        "missing_fields": [],
        "raw_text": raw_text,
        "needs_more_info": False
    }
    amt = search(r"Amount: ([0-9]+)", raw_text)
    fields["amount"] = float(amt) if amt else None
    required = ["amount", "bill_date", "gst_number"]
    for f in required:
        if not fields.get(f):
            fields["missing_fields"].append(f)
    if fields["missing_fields"]:
        fields["needs_more_info"] = True
    return ExtractedClaim(**fields)

if __name__ == "__main__":
    import sys
    txt_path = sys.argv[1]
    claim_id = Path(txt_path).stem
    with open(txt_path, "r", encoding="utf-8") as f:
        raw_text = f.read()
    claim = baseline_extract(raw_text, claim_id)
    print(claim.model_dump_json(indent=2))
