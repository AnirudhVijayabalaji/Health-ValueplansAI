"""
Level 1 extractor for Health-ValueplansAI Track A.
- Uses PyMuPDF (fitz) for PDF extraction
- Gemini Flash (google-genai) for LLM extraction (if GEMINI_API_KEY is set)
- Pydantic v2 for schema
- Regex fallback if LLM unavailable
"""
import os
import re
from typing import List, Optional
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

try:
    import google.generativeai as genai
except ImportError:
    genai = None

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

def extract_text_from_pdf(pdf_path: str) -> str:
    if fitz is None:
        raise ImportError("PyMuPDF (fitz) is not installed.")
    doc = fitz.open(pdf_path)
    text = "\n".join(page.get_text() for page in doc)
    doc.close()
    return text

# Regex fallback extraction
def regex_extract(raw_text: str, claim_id: str) -> ExtractedClaim:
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
    # Required fields
    # Always require amount and bill_date
    for f in ["amount", "bill_date"]:
        if not fields.get(f):
            fields["missing_fields"].append(f)
    # GSTIN required only if amount >= 2500
    if fields["amount"] is not None and fields["amount"] >= 2500:
        if not fields.get("gst_number") or len(str(fields["gst_number"])) != 15:
            fields["missing_fields"].append("gst_number")
    if fields["missing_fields"]:
        fields["needs_more_info"] = True
    return ExtractedClaim(**fields)

# LLM extraction (Gemini Flash)
def gemini_extract(raw_text: str, claim_id: str) -> ExtractedClaim:
    if genai is None or not os.getenv("GEMINI_API_KEY"):
        return regex_extract(raw_text, claim_id)
    genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
    model = genai.GenerativeModel("gemini-1.5-flash-latest")
    prompt = f"""
Extract the following fields from the bill text as JSON:
- claim_id, employee_id, grade, trip_purpose, travel_dates, vendor, bill_date, bill_number, amount, category, gst_number
If any required field is missing, set needs_more_info=True and list missing_fields.
Bill text:\n{raw_text}
"""
    resp = model.generate_content(prompt)
    try:
        data = resp.candidates[0].content.parts[0].text
        import json
        parsed = json.loads(data)
        parsed["raw_text"] = raw_text
        if "missing_fields" not in parsed:
            parsed["missing_fields"] = []
        if "needs_more_info" not in parsed:
            parsed["needs_more_info"] = False
        return ExtractedClaim(**parsed)
    except Exception:
        return regex_extract(raw_text, claim_id)

def extract_claim_from_txt(txt_path: str, claim_id: str) -> ExtractedClaim:
    with open(txt_path, "r", encoding="utf-8") as f:
        raw_text = f.read()
    if genai is not None and os.getenv("GEMINI_API_KEY"):
        return gemini_extract(raw_text, claim_id)
    else:
        return regex_extract(raw_text, claim_id)

# Example usage:
if __name__ == "__main__":
    import sys
    txt_path = sys.argv[1]
    claim_id = Path(txt_path).stem
    claim = extract_claim_from_txt(txt_path, claim_id)
    print(claim.model_dump_json(indent=2))
