import argparse
import csv
import json
from pathlib import Path
from typing import List, Dict, Any, Optional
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
) -> Dict[str, Any]:
    """
    Runs the M3 decision engine over any labelled OR unlabelled dataset.
    - If 'label' / 'expected_decision' is present, computes accuracy and error buckets.
    - Always writes predictions to output_csv (claim_id, decision, rule_number).
    """
    rag = PolicyRAG(policy_path)
    predictions: List[Dict[str, str]] = []
    total_labelled = 0
    correct = 0
    error_buckets: Dict[str, int] = {}

    for item in dataset:
        claim = item.get("claim", item)
        sql_check = item.get("sql_check", {
            "is_duplicate": False,
            "duplicate_bill_id": None,
            "daily_meal_total": 0.0,
            "prior_claims_count": 0,
        })
        result = decide_claim(claim, sql_check, rag=rag, policy_path=policy_path)
        predictions.append(result)

        gold = item.get("label") or item.get("expected_decision")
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
