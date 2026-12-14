"""Benchmark MongoDB query plans (before vs. after indexing) on 50,000 claim rows (Member 2).

Usage:
    python -m db.benchmark_plans                  # Uses MONGO_URI from .env (falls back to --mock if requested)
    python -m db.benchmark_plans --mock --rows 50000
"""

from __future__ import annotations

import argparse
import json
import random
import time
from datetime import date, timedelta
from typing import Any

from pymongo.database import Database

from db.indexes import drop_secondary_indexes, ensure_indexes
from db.queries import bulk_load_history, get_db


def generate_synthetic_claims(n_rows: int = 50_000, seed: int = 42) -> list[dict[str, Any]]:
    """Generate n_rows deterministic claim documents for index benchmarking."""
    rng = random.Random(seed)
    categories = ["meal", "travel", "lodging", "transport", "supplies"]
    vendors = [
        "Cafe Coffee Day",
        "Saravana Bhavan",
        "IndiGo Airlines",
        "Taj Hotels",
        "Uber India",
        "Office Depot",
    ]
    grades = ["L1", "L2", "L3", "L4", "L5"]
    start_date = date(2025, 1, 1)

    docs: list[dict[str, Any]] = []
    for i in range(n_rows):
        emp_num = (i % 500) + 1
        bill_dt = (start_date + timedelta(days=i % 180)).isoformat()
        cat = categories[i % len(categories)]
        vendor = vendors[i % len(vendors)]
        docs.append(
            {
                "claim_id": f"HIST-{i:06d}",
                "employee_id": f"EMP-{emp_num:04d}",
                "grade": grades[emp_num % len(grades)],
                "trip_purpose": "Client visit",
                "travel_dates": {"start": bill_dt, "end": bill_dt},
                "vendor": vendor,
                "bill_date": bill_dt,
                "bill_number": f"INV-{i:06d}",
                "amount": round(rng.uniform(120.0, 2400.0), 2),
                "category": cat,
                "gst_number": "29ABCDE1234F1Z5",
                "missing_fields": [],
                "raw_text": "",
                "pre_approved": (i % 10 == 0),
                "status": "approve",
            }
        )
    return docs


def _extract_mongo_plan_stats(explain_doc: dict[str, Any]) -> dict[str, Any]:
    exec_stats = explain_doc.get("executionStats", {})
    winning = (
        explain_doc.get("queryPlanner", {}).get("winningPlan", {})
    )
    # Aggregation explain nests stages under stages[0].$cursor
    if not exec_stats and "stages" in explain_doc and explain_doc["stages"]:
        cursor_stage = explain_doc["stages"][0].get("$cursor", {})
        exec_stats = cursor_stage.get("executionStats", {})
        winning = cursor_stage.get("queryPlanner", {}).get("winningPlan", {})

    def _find_stage(plan: dict[str, Any]) -> str:
        if "queryPlan" in plan and isinstance(plan["queryPlan"], dict):
            return _find_stage(plan["queryPlan"])
        stage = plan.get("stage", "UNKNOWN")
        if stage in {"COLLSCAN", "IXSCAN"}:
            return stage
        if "inputStage" in plan:
            return _find_stage(plan["inputStage"])
        if "inputStages" in plan and plan["inputStages"]:
            return _find_stage(plan["inputStages"][0])
        return stage

    return {
        "stage": _find_stage(winning),
        "executionTimeMillis": exec_stats.get("executionTimeMillis"),
        "totalDocsExamined": exec_stats.get("totalDocsExamined"),
        "totalKeysExamined": exec_stats.get("totalKeysExamined"),
        "nReturned": exec_stats.get("nReturned"),
    }


def _measure_queries(db: Database, is_mock: bool) -> dict[str, dict[str, Any]]:
    target_emp = "EMP-0001"
    target_date = "2025-01-01"
    sample_doc = db["claims"].find_one({}, {"_id": 0, "vendor": 1, "bill_number": 1, "bill_date": 1}, sort=[("_id", -1)])
    target_vendor = sample_doc["vendor"] if sample_doc else "Cafe Coffee Day"
    target_bill = sample_doc["bill_number"] if sample_doc else "INV-000000"
    target_bill_date = sample_doc["bill_date"] if sample_doc else "2025-01-01"

    results: dict[str, dict[str, Any]] = {}

    if not is_mock:
        # 1. Duplicate bill lookup
        dup_exp = db.command(
            {
                "explain": {
                    "find": "claims",
                    "filter": {
                        "vendor": target_vendor,
                        "bill_number": target_bill,
                        "bill_date": target_bill_date,
                    },
                    "limit": 1,
                },
                "verbosity": "executionStats",
            }
        )
        results["duplicate_bill_lookup"] = _extract_mongo_plan_stats(dup_exp)

        # 2. Daily meal-cap aggregation
        meal_exp = db.command(
            {
                "explain": {
                    "aggregate": "claims",
                    "pipeline": [
                        {
                            "$match": {
                                "employee_id": target_emp,
                                "bill_date": target_date,
                                "category": "meal",
                            }
                        },
                        {
                            "$group": {
                                "_id": {"employee_id": "$employee_id", "bill_date": "$bill_date"},
                                "daily_meal_total": {"$sum": "$amount"},
                            }
                        },
                    ],
                    "cursor": {},
                },
                "verbosity": "executionStats",
            }
        )
        results["daily_meal_aggregation"] = _extract_mongo_plan_stats(meal_exp)

        # 3. Employee history count
        hist_exp = db.command(
            {
                "explain": {
                    "find": "claims",
                    "filter": {"employee_id": target_emp},
                },
                "verbosity": "executionStats",
            }
        )
        results["employee_history_lookup"] = _extract_mongo_plan_stats(hist_exp)
        return results

    # Mock fallback: measure wall-clock latency across 3 queries
    t0 = time.perf_counter()
    _ = db["claims"].find_one(
        {"vendor": target_vendor, "bill_number": target_bill}
    )
    t1 = time.perf_counter()
    _ = list(
        db["claims"].aggregate(
            [
                {"$match": {"employee_id": target_emp, "bill_date": target_date, "category": "meal"}},
                {"$group": {"_id": "$employee_id", "daily_meal_total": {"$sum": "$amount"}}},
            ]
        )
    )
    t2 = time.perf_counter()
    _ = db["claims"].count_documents({"employee_id": target_emp})
    t3 = time.perf_counter()

    results["duplicate_bill_lookup"] = {
        "stage": "MOCK_SCAN",
        "executionTimeMillis": round((t1 - t0) * 1000, 3),
    }
    results["daily_meal_aggregation"] = {
        "stage": "MOCK_SCAN",
        "executionTimeMillis": round((t2 - t1) * 1000, 3),
    }
    results["employee_history_lookup"] = {
        "stage": "MOCK_SCAN",
        "executionTimeMillis": round((t3 - t2) * 1000, 3),
    }
    return results


def run_benchmark(
    db: Database | None = None,
    n_rows: int = 50_000,
    use_mock: bool = False,
) -> dict[str, Any]:
    """Seed n_rows into claims and capture before/after index query plans."""
    target_db = db if db is not None else get_db(use_mock=use_mock, ensure_setup=False)
    is_mock = type(target_db.client).__module__.startswith("mongomock")

    # Reset claims for clean benchmark
    target_db["claims"].drop()
    docs = generate_synthetic_claims(n_rows=n_rows)
    bulk_load_history(docs, db=target_db, batch_size=5000)

    # Before indexing
    drop_secondary_indexes(target_db, "claims")
    before = _measure_queries(target_db, is_mock=is_mock)

    # After indexing
    ensure_indexes(target_db)
    after = _measure_queries(target_db, is_mock=is_mock)

    return {
        "rows": n_rows,
        "backend": "mongomock" if is_mock else "mongodb",
        "before_indexing": before,
        "after_indexing": after,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark MongoDB query plans on 50k rows")
    parser.add_argument("--rows", type=int, default=50_000)
    parser.add_argument("--mock", action="store_true", help="Run against in-memory mongomock")
    args = parser.parse_args()

    report = run_benchmark(n_rows=args.rows, use_mock=args.mock)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
