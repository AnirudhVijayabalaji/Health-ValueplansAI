"""
Generates 50,000 historical claim rows for Health-ValueplansAI.
Output: data/history_50k.csv
"""
import csv
import random
import string
from datetime import datetime, timedelta
from pathlib import Path

SEED = 42
random.seed(SEED)

DATA_DIR = Path(__file__).parent
OUT_FILE = DATA_DIR / "history_50k.csv"

CATEGORIES = ["meal", "cab", "hotel", "train"]
VENDORS = ["Ola", "Uber", "Taj Hotel", "ITC", "IRCTC", "Barista"]
EMPLOYEE_IDS = [f"E{str(i).zfill(3)}" for i in range(1, 201)]

start_date = datetime(2022, 1, 1)
end_date = datetime(2026, 12, 1)

def random_gstin():
    return f"{random.randint(10,99)}" + ''.join(random.choices(string.ascii_uppercase+string.digits, k=10)) + random.choice(string.ascii_uppercase) + str(random.randint(0,9)) + random.choice(string.ascii_uppercase)

def random_date():
    delta = end_date - start_date
    return (start_date + timedelta(days=random.randint(0, delta.days))).strftime("%Y-%m-%d")

with open(OUT_FILE, "w", newline='', encoding="utf-8") as f:
    writer = csv.writer(f)
    writer.writerow(["history_id", "employee_id", "vendor", "bill_number", "bill_date", "amount", "category", "gst_number"])
    for i in range(50000):
        history_id = f"H{str(i+1).zfill(6)}"
        employee_id = random.choice(EMPLOYEE_IDS)
        vendor = random.choice(VENDORS)
        bill_number = ''.join(random.choices(string.ascii_uppercase+string.digits, k=8))
        bill_date = random_date()
        amount = random.randint(200, 7000)
        category = random.choice(CATEGORIES)
        gst_number = random_gstin() if amount >= 2500 else ""
        writer.writerow([history_id, employee_id, vendor, bill_number, bill_date, amount, category, gst_number])

print(f"Generated {OUT_FILE}")
