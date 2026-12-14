"""
Deterministically splits all_claims.json into dev/test sets with labels separated for sealed test.
"""
import json
import random
from pathlib import Path
from collections import defaultdict

SEED = 42
randomizer = random.Random(SEED)

DATA_DIR = Path(__file__).parent
with open(DATA_DIR / "all_claims.json", "r", encoding="utf-8") as f:
    claims = json.load(f)

if len(claims) != 100:
    raise ValueError(f"Expected 100 claims, found {len(claims)}")

claim_ids = [claim["claim_id"] for claim in claims]
if len(claim_ids) != len(set(claim_ids)):
    raise ValueError("Claim IDs must be unique before splitting")

valid_decisions = {"approve", "reject", "needs_more_info"}
valid_rules = {f"R{number}" for number in range(1, 11)}
for claim in claims:
    if claim.get("decision") not in valid_decisions or claim.get("rule_number") not in valid_rules:
        raise ValueError(f"Claim {claim['claim_id']} has a missing or invalid ground-truth label")

# Allocate the 30 test records proportionally by category using largest remainders.
cat_buckets = defaultdict(list)
for claim in claims:
    cat_buckets[claim["category"]].append(claim)

test_counts = {}
for category in sorted(cat_buckets):
    test_counts[category] = len(cat_buckets[category]) * 30 // len(claims)
remaining = 30 - sum(test_counts.values())
categories_by_remainder = sorted(
    cat_buckets,
    key=lambda category: (-(len(cat_buckets[category]) * 30 % len(claims)), category),
)
for category in categories_by_remainder:
    if remaining == 0:
        break
    if test_counts[category] < len(cat_buckets[category]):
        test_counts[category] += 1
        remaining -= 1
if remaining:
    raise ValueError("Could not allocate exactly 30 stratified test claims")

dev, test = [], []
for category in sorted(cat_buckets):
    bucket = cat_buckets[category]
    randomizer.shuffle(bucket)
    category_test_count = test_counts[category]
    test.extend(bucket[:category_test_count])
    dev.extend(bucket[category_test_count:])

randomizer.shuffle(dev)
randomizer.shuffle(test)
if len(dev) != 70 or len(test) != 30:
    raise ValueError(f"Expected a 70/30 split; got {len(dev)}/{len(test)}")
if {claim["claim_id"] for claim in dev} & {claim["claim_id"] for claim in test}:
    raise ValueError("Dev and sealed test claim IDs overlap")

test_labels = [
    {
        "claim_id": claim["claim_id"],
        "decision": claim["decision"],
        "rule_number": claim["rule_number"],
    }
    for claim in test
]
sealed_test = []
for claim in test:
    unlabelled_claim = dict(claim)
    unlabelled_claim.pop("decision")
    unlabelled_claim.pop("rule_number")
    sealed_test.append(unlabelled_claim)

with open(DATA_DIR / "dev.json", "w", encoding="utf-8") as f:
    json.dump(dev, f, indent=2)
with open(DATA_DIR / "sealed_test.json", "w", encoding="utf-8") as f:
    json.dump(sealed_test, f, indent=2)
with open(DATA_DIR / "sealed_test_labels.json", "w", encoding="utf-8") as f:
    json.dump(test_labels, f, indent=2)

print(f"Split into {len(dev)} dev and {len(test)} sealed test claims.")
