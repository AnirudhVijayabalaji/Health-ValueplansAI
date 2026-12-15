"""Lean FastAPI service for Expense Claim Checker (Member 2).

Orchestration flow:
    extract_claim() -> check_and_record_bill() -> decide_claim() -> save_decision_audit()
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv
from fastapi import Body, Depends, FastAPI, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from pymongo.database import Database

from db.queries import (
    DecisionResult,
    ExtractedClaim,
    SqlCheckResult,
    check_and_record_bill,
    get_db,
    save_decision_audit,
)

load_dotenv()


def _resolve_git_sha() -> str:
    env_sha = os.getenv("GIT_SHA", "").strip()
    if env_sha and env_sha != "dev":
        return env_sha
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        return out or env_sha or "unknown"
    except Exception:
        return env_sha or "unknown"


class EvaluateRequest(BaseModel):
    """Input payload for POST /evaluate.

    Supports either a pre-extracted structured `claim` (useful for M2 integration
    and direct API callers) or `raw_text` (delegated to M1's extract_claim).
    """

    claim: ExtractedClaim | None = None
    raw_text: str | None = Field(
        default=None,
        description="Unstructured claim text to parse via M1 extract_claim().",
    )
    claim_id: str | None = Field(
        default=None,
        description="Optional claim identifier when submitting raw_text.",
    )


class EvaluateResponse(BaseModel):
    """Structured evaluation response combining DB checks and final decision."""

    claim_id: str
    decision: str
    rule_number: str
    reason: str
    sql_check: SqlCheckResult
    extracted_claim: ExtractedClaim
    audit_recorded: bool = True
    decider_mode: str = "m3_decide"


class HealthResponse(BaseModel):
    status: str
    db_backend: str
    db_name: str
    db_connected: bool
    latency_ms: float


class VersionResponse(BaseModel):
    service: str
    version: str
    git_sha: str
    llm_model: str
    db_backend: str


def _load_extractor() -> Callable[..., ExtractedClaim | dict[str, Any]] | None:
    try:
        from src.extract import extract_claim  # type: ignore

        return extract_claim
    except ImportError:
        return None


def _load_decider() -> Callable[..., DecisionResult | dict[str, Any]] | None:
    try:
        from src.decide import decide_claim  # type: ignore

        return decide_claim
    except ImportError:
        return None


def _fallback_decide_claim(
    extracted: ExtractedClaim,
    sql_check: SqlCheckResult,
) -> DecisionResult:
    """Deterministic pre-integration fallback used only before M3 merges src/decide.py."""
    meal_cap = float(os.getenv("DAILY_MEAL_CAP", "1500.0"))

    if sql_check.is_duplicate:
        return DecisionResult(
            claim_id=extracted.claim_id,
            decision="reject",
            rule_number="RULE-DUP-01",
            reason=(
                f"Duplicate bill detected matching existing claim "
                f"{sql_check.duplicate_bill_id}."
            ),
        )

    if extracted.missing_fields or extracted.amount is None or not extracted.bill_date:
        missing = extracted.missing_fields or ["amount/bill_date"]
        return DecisionResult(
            claim_id=extracted.claim_id,
            decision="needs_more_info",
            rule_number="RULE-INFO-01",
            reason=f"Missing required claim fields: {', '.join(missing)}.",
        )

    if (
        (extracted.category or "").lower() == "meal"
        and sql_check.daily_meal_total > meal_cap
        and not extracted.pre_approved
    ):
        return DecisionResult(
            claim_id=extracted.claim_id,
            decision="reject",
            rule_number="RULE-MEAL-01",
            reason=(
                f"Daily meal total {sql_check.daily_meal_total:.2f} exceeds "
                f"cap {meal_cap:.2f}."
            ),
        )

    return DecisionResult(
        claim_id=extracted.claim_id,
        decision="approve",
        rule_number="RULE-BASE-01",
        reason="Passed deterministic duplicate, completeness, and meal-cap checks.",
    )


def get_database() -> Database:
    return get_db()


app = FastAPI(
    title="Expense Claim Checker API",
    description="Track A (LLM / RAG) Expense Claim Checker backed by MongoDB (Member 2).",
    version=os.getenv("APP_VERSION", "0.1.0"),
)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def root_workbench() -> HTMLResponse:
    """Serve the Expense Audit Workbench UI at /."""
    html_path = Path(__file__).resolve().parent.parent / "static" / "index.html"
    if html_path.exists():
        return HTMLResponse(html_path.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Expense Claim Checker API</h1><p>Visit <a href='/docs'>/docs</a>.</p>")


@app.get("/api/dev-claims", include_in_schema=False)
def api_dev_claims() -> dict[str, Any]:
    from src.ui_server import evaluate_batch_claims, load_dev_claims, load_policy
    batch = evaluate_batch_claims(load_dev_claims(), fast_offline=True)
    return {
        "claims": batch["claims"],
        "policy": load_policy(),
        "eval_summary": {
            "total": batch["total"],
            "labelled": batch["labelled"],
            "correct": batch["correct"],
            "accuracy": batch["accuracy"],
            "error_buckets": batch["error_buckets"],
        },
    }


@app.post("/api/evaluate-live", include_in_schema=False)
def api_evaluate_live(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from src.ui_server import evaluate_live
    return evaluate_live(payload)


@app.post("/api/evaluate-batch", include_in_schema=False)
def api_evaluate_batch(payload: Any = Body(...)) -> dict[str, Any]:
    from src.ui_server import evaluate_batch_claims
    claims = payload.get("claims") if isinstance(payload, dict) else payload
    if not isinstance(claims, list):
        raise HTTPException(status_code=400, detail="Expected a JSON list of claims or {'claims': [...]}.")
    return evaluate_batch_claims(claims)


@app.post("/api/upload-policy", include_in_schema=False)
def api_upload_policy(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from src.ui_server import upload_policy
    try:
        return upload_policy(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/mongo-essentials", include_in_schema=False)
def api_mongo_essentials() -> dict[str, Any]:
    from src.ui_server import get_mongo_essentials
    return get_mongo_essentials()


@app.get("/health", response_model=HealthResponse, tags=["system"])
def health(db: Database = Depends(get_database)) -> HealthResponse:
    """Verify API readiness and MongoDB connectivity."""
    is_mock = type(db.client).__module__.startswith("mongomock")
    backend = "mongomock" if is_mock else "mongodb"
    t0 = time.perf_counter()
    try:
        if is_mock:
            db.list_collection_names()
        else:
            db.client.admin.command("ping")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database health check failed: {exc}",
        ) from exc
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    return HealthResponse(
        status="ok",
        db_backend=backend,
        db_name=db.name,
        db_connected=True,
        latency_ms=latency_ms,
    )


@app.get("/version", response_model=VersionResponse, tags=["system"])
def version() -> VersionResponse:
    """Return service version, git SHA, configured LLM model, and DB backend."""
    is_mock = os.getenv("USE_MOCK_DB", "false").strip().lower() in {"1", "true", "yes"}
    return VersionResponse(
        service="expense-claim-checker",
        version=os.getenv("APP_VERSION", "0.1.0"),
        git_sha=_resolve_git_sha(),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
        db_backend="mongomock" if is_mock else "mongodb",
    )


@app.post("/evaluate", response_model=EvaluateResponse, tags=["claims"])
def evaluate_claim(
    payload: EvaluateRequest,
    db: Database = Depends(get_database),
) -> EvaluateResponse:
    """Evaluate an expense claim end-to-end and persist an audit log."""
    if payload.claim is not None:
        extracted = payload.claim
    elif payload.raw_text:
        extractor = _load_extractor()
        if extractor is None:
            raise HTTPException(
                status_code=status.HTTP_501_NOT_IMPLEMENTED,
                detail=(
                    "Raw text extraction requires M1 src/extract.py (extract_claim). "
                    "Submit a structured `claim` object or merge M1 branch."
                ),
            )
        raw_result = extractor(payload.raw_text, claim_id=payload.claim_id)
        extracted = (
            raw_result
            if isinstance(raw_result, ExtractedClaim)
            else ExtractedClaim.model_validate(raw_result)
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Provide either `claim` (ExtractedClaim) or `raw_text`.",
        )

    try:
        sql_check = check_and_record_bill(extracted, db=db)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    decider = _load_decider()
    if decider is not None:
        decider_mode = "m3_decide"
        raw_decision = decider(extracted, sql_check)
        decision = (
            raw_decision
            if isinstance(raw_decision, DecisionResult)
            else DecisionResult.model_validate(raw_decision)
        )
    else:
        decider_mode = "m2_deterministic_fallback"
        decision = _fallback_decide_claim(extracted, sql_check)

    save_decision_audit(decision, check_result=sql_check, db=db)

    return EvaluateResponse(
        claim_id=decision.claim_id,
        decision=decision.decision,
        rule_number=decision.rule_number,
        reason=decision.reason,
        sql_check=sql_check,
        extracted_claim=extracted,
        audit_recorded=True,
        decider_mode=decider_mode,
    )
