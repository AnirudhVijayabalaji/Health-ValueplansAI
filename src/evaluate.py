import argparse
import csv
import json
from pathlib import Path
from typing import List, Dict, Any, Optional
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass
from src.rag_policy import PolicyRAG
from src.decide import decide_claim


def load_dataset(path: str | Path) -> List[Dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Dataset not found: {path}")
    if p.suffix == ".jsonl":
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return json.loads(p.read_text(encoding="utf-8"))


def evaluate_dataset(
    dataset: List[Dict[str, Any]],
    policy_path: str = "policy/policy_v1.md",
    output_csv: Optional[str | Path] = "data/predictions.csv",
    rag: Optional[PolicyRAG] = None,
) -> Dict[str, Any]:
    """
    Runs the M3 decision engine over any labelled OR unlabelled dataset.
    - If 'label' / 'expected_decision' is present, computes accuracy and error buckets.
    - Always writes predictions to output_csv (claim_id, decision, rule_number).
    """
    rag = rag or PolicyRAG(policy_path)
    predictions: List[Dict[str, str]] = []
    total_labelled = 0
    correct = 0
    error_buckets: Dict[str, int] = {}

    # Pre-compute employee-day meal totals (deduplicated by bill) so batch & UI meal meters stay consistent
    day_meal_totals: Dict[tuple, float] = {}
    day_meal_counts: Dict[tuple, int] = {}
    counted_meal_bills: set = set()
    for item in dataset:
        c = item.get("claim", item)
        if "sql_check" in item:
            continue
        emp_id = c.get("employee_id")
        b_num = c.get("bill_number")
        b_date = c.get("bill_date")
        amt = c.get("amount")
        cat = str(c.get("category") or "").lower()
        if "meal" in cat and amt is not None and b_date:
            m_key = (emp_id, b_num, b_date, amt)
            if m_key not in counted_meal_bills:
                counted_meal_bills.add(m_key)
                d_key = (emp_id, b_date)
                day_meal_totals[d_key] = day_meal_totals.get(d_key, 0.0) + float(amt)
                day_meal_counts[d_key] = day_meal_counts.get(d_key, 0) + 1

    seen_bills: set = set()
    total_items = len(dataset)
    for idx, item in enumerate(dataset, start=1):
        claim = item.get("claim", item)
        if "sql_check" in item:
            sql_check = item["sql_check"]
        else:
            emp_id = claim.get("employee_id")
            b_num = claim.get("bill_number")
            b_date = claim.get("bill_date")
            amt = claim.get("amount")
            bill_key = (emp_id, b_num, b_date, amt)
            is_dup = bool(b_num and b_date and amt is not None and bill_key in seen_bills)
            if b_num and b_date and amt is not None:
                seen_bills.add(bill_key)
            meal_key = (emp_id, b_date)
            sql_check = {
                "is_duplicate": is_dup,
                "duplicate_bill_id": b_num if is_dup else None,
                "daily_meal_total": day_meal_totals.get(meal_key, 0.0),
                "prior_claims_count": max(0, day_meal_counts.get(meal_key, 0) - 1),
            }
        result = decide_claim(claim, sql_check, rag=rag, policy_path=policy_path)
        predictions.append(result)
        if output_csv:
            print(f"[{idx}/{total_items}] {result['claim_id']} -> {result['decision']} ({result['rule_number']})", flush=True)

        gold = item.get("label") or item.get("expected_decision") or item.get("decision")
        if gold:
            total_labelled += 1
            if result["decision"] == gold:
                correct += 1
            else:
                bucket = f"{gold}->{result['decision']}"
                error_buckets[bucket] = error_buckets.get(bucket, 0) + 1

    if output_csv:
        out_path = Path(output_csv)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["claim_id", "decision", "rule_number"])
            writer.writeheader()
            for p in predictions:
                writer.writerow({
                    "claim_id": p["claim_id"],
                    "decision": p["decision"],
                    "rule_number": p["rule_number"],
                })

    accuracy = round(correct / total_labelled, 4) if total_labelled > 0 else None
    return {
        "total": len(predictions),
        "labelled": total_labelled,
        "correct": correct,
        "accuracy": accuracy,
        "error_buckets": error_buckets,
        "predictions": predictions,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate M3 Expense Claim Decision Engine")
    parser.add_argument("--input", required=True, help="Path to JSON or JSONL claims dataset")
    parser.add_argument("--policy", default="policy/policy_v1.md", help="Path to policy markdown")
    parser.add_argument("--output", default="data/predictions.csv", help="Path to output predictions.csv")
    args = parser.parse_args()

    data = load_dataset(args.input)
    report = evaluate_dataset(data, policy_path=args.policy, output_csv=args.output)
    print(json.dumps({k: v for k, v in report.items() if k != "predictions"}, indent=2))
