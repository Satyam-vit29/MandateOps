from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.config import settings
from app.database import get_db
from app.models.audit_log import AuditAction, AuditLog
from app.models.case import Case, CaseStatus
from app.models.compliance_history import DeadlineAmendment, DeadlineDecision
from app.models.directive import Directive, DirectiveStatus
from app.models.operations import ExtractionFieldDecision, ExtractionRun
from app.models.user import User, UserRole
from app.schemas.case import CaseDetailResponse, CaseOut, CaseStatusResponse, ReviewResponse, VerifyRequest
from app.schemas.directive import DirectiveOut
from app.security import get_current_user, require_roles
from app.services.audit_service import append_audit_log
from app.services.authorization import get_authorized_case
from app.services.risk_calculator import compute_risk
from app.services.processing_pipeline import create_extraction_run, launch_processing_task


router = APIRouter(prefix="/api/cases", tags=["cases"])
_EXTRACTION_FIELDS = {
    "directive_text",
    "source_paragraph",
    "confidence_score",
    "owner_designation",
    "owner_department",
    "deadline",
    "deadline_basis",
    "requires_human_review",
    "directive_type",
    "is_enforceable",
    "legal_confidence",
    "deadline_convention",
    "notes",
}


class ExtractionFieldAcceptRequest(BaseModel):
    directive_id: str
    candidate_index: int = Field(ge=0)
    field_name: Literal[
        "directive_text",
        "source_paragraph",
        "confidence_score",
        "owner_designation",
        "owner_department",
        "deadline",
        "deadline_basis",
        "requires_human_review",
        "directive_type",
        "is_enforceable",
        "legal_confidence",
        "deadline_convention",
        "notes",
    ]
    reason: str = Field(min_length=3, max_length=2000)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Reason must contain at least 3 non-whitespace characters")
        return value


def _progress_from_status(case_status: CaseStatus) -> tuple[int, str]:
    if case_status == CaseStatus.PROCESSING:
        return 50, "Processing (OCR/AI/rules engine)"
    if case_status == CaseStatus.PENDING_REVIEW:
        return 100, "Ready for review"
    if case_status == CaseStatus.VERIFIED:
        return 100, "Verified"
    if case_status == CaseStatus.ACTIVE:
        return 100, "Active"
    if case_status == CaseStatus.CLOSED:
        return 100, "Closed"
    return 0, "Unknown"


@router.get("/{case_id}/pdf")
async def serve_pdf(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> FileResponse:
    case = await get_authorized_case(db, case_id, user)
    path = Path(case.pdf_path).resolve()
    storage_root = Path(settings.storage_path).resolve()
    if storage_root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="PDF file not found")
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{path.name}"'},
    )


@router.get("/{case_id}/status", response_model=CaseStatusResponse)
async def case_status(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CaseStatusResponse:
    case = await get_authorized_case(db, case_id, user)
    latest_run = await db.scalar(
        select(ExtractionRun)
        .where(ExtractionRun.case_id == case.id)
        .order_by(ExtractionRun.run_number.desc())
        .limit(1)
    )
    if case.status == CaseStatus.PROCESSING and latest_run and latest_run.status == "failed":
        return CaseStatusResponse(
            status=case.status,
            progress_percent=0,
            message="Extraction failed; inspect the run and retry from review.",
            error_message=latest_run.error_message,
        )
    pct, msg = _progress_from_status(case.status)
    return CaseStatusResponse(status=case.status, progress_percent=pct, message=msg)


@router.get("/{case_id}/review", response_model=ReviewResponse)
async def review(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> ReviewResponse:
    case = await get_authorized_case(db, case_id, user)
    directives = (
        await db.execute(select(Directive).where(Directive.case_id == case.id).order_by(Directive.id))
    ).scalars().all()
    return ReviewResponse(
        case=CaseOut.model_validate(case, from_attributes=True),
        directives=[DirectiveOut.model_validate(d, from_attributes=True) for d in directives],
    )


@router.post("/{case_id}/verify")
async def verify(
    case_id: str,
    payload: VerifyRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    case = await get_authorized_case(db, case_id, user)
    locked_case = (
        await db.execute(select(Case).where(Case.id == case.id).with_for_update())
    ).scalars().one()
    if locked_case.status not in (CaseStatus.PENDING_REVIEW,):
        raise HTTPException(status_code=409, detail="Case is not awaiting verification")

    directives = (
        await db.execute(
            select(Directive).where(Directive.case_id == case.id).order_by(Directive.id).with_for_update()
        )
    ).scalars().all()
    by_id = {directive.id: directive for directive in directives}
    incoming_ids = [incoming.id for incoming in payload.directives]
    if len(incoming_ids) != len(set(incoming_ids)) or set(incoming_ids) != set(by_id):
        raise HTTPException(status_code=400, detail="Verification must include each case directive exactly once")
    if any(d.status != DirectiveStatus.PENDING_REVIEW for d in directives):
        raise HTTPException(status_code=409, detail="All directives must be pending review")

    now = datetime.now(timezone.utc)
    for incoming in payload.directives:
        directive = by_id[incoming.id]
        original = {
            "directive_text": directive.directive_text,
            "source_paragraph": directive.source_paragraph,
            "confidence_score": directive.confidence_score,
            "owner_designation": directive.owner_designation,
            "owner_department": directive.owner_department,
            "deadline": directive.deadline.isoformat() if directive.deadline else None,
            "deadline_basis": directive.deadline_basis,
            "requires_human_review": directive.requires_human_review,
            "directive_type": directive.directive_type,
            "is_enforceable": directive.is_enforceable,
            "notes": directive.notes,
        }
        if directive.extraction_snapshot is None:
            directive.extraction_snapshot = original

        old_deadline = directive.deadline
        directive.directive_text = incoming.directive_text
        directive.source_paragraph = incoming.source_paragraph
        directive.confidence_score = incoming.confidence_score
        directive.owner_designation = incoming.owner_designation
        directive.owner_department = incoming.owner_department
        directive.deadline = incoming.deadline
        directive.deadline_basis = incoming.deadline_basis
        directive.requires_human_review = incoming.requires_human_review
        directive.directive_type = incoming.directive_type
        directive.is_enforceable = incoming.is_enforceable
        directive.notes = incoming.notes
        directive.status = DirectiveStatus.VERIFIED
        directive.verified_by = user.id
        directive.verified_at = now
        directive.risk_level = compute_risk(directive, now.date())

        amendment = DeadlineAmendment(
            directive_id=directive.id,
            previous_deadline=old_deadline,
            proposed_deadline=directive.deadline,
            change_type="source" if old_deadline == directive.deadline else "correction",
            source=(
                "Court judgment extraction"
                + (f"; source paragraph: {directive.source_paragraph}" if directive.source_paragraph else "")
            ),
            basis=directive.deadline_basis or "No computable deadline; manual review required",
            reason=payload.reason,
            proposed_by=user.id,
            proposed_at=now,
        )
        db.add(amendment)
        await db.flush()
        db.add(
            DeadlineDecision(
                amendment_id=amendment.id,
                reviewer_id=user.id,
                action="approved",
                reason=payload.reason,
                decided_at=now,
            )
        )
        await append_audit_log(
            db,
            table_name="directives",
            record_id=directive.id,
            action=AuditAction.VERIFIED,
            officer_id=user.id,
            officer_name=user.name,
            old_value=original,
            new_value={
                "status": directive.status.value,
                "deadline": directive.deadline.isoformat() if directive.deadline else None,
                "risk_level": directive.risk_level.value if directive.risk_level else None,
                "reason": payload.reason,
            },
        )

    locked_case.status = CaseStatus.VERIFIED
    await append_audit_log(
        db,
        table_name="cases",
        record_id=locked_case.id,
        action=AuditAction.VERIFIED,
        officer_id=user.id,
        officer_name=user.name,
        old_value={"status": CaseStatus.PENDING_REVIEW.value},
        new_value={"status": CaseStatus.VERIFIED.value, "reason": payload.reason},
    )
    try:
        await db.commit()
    except StaleDataError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Case changed concurrently; reload and retry") from exc
    return {"ok": True}


@router.get("/{case_id}/extraction-runs")
async def extraction_runs(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    case = await get_authorized_case(db, case_id, user)
    runs = (
        await db.execute(
            select(ExtractionRun)
            .where(ExtractionRun.case_id == case.id)
            .order_by(ExtractionRun.run_number.desc())
        )
    ).scalars().all()
    decisions = (
        await db.execute(
            select(ExtractionFieldDecision)
            .where(ExtractionFieldDecision.run_id.in_([run.id for run in runs]))
            .order_by(ExtractionFieldDecision.accepted_at)
        )
    ).scalars().all() if runs else []
    decisions_by_run: dict[str, list[dict]] = {}
    for decision in decisions:
        decisions_by_run.setdefault(decision.run_id, []).append(
            {
                "directive_id": decision.directive_id,
                "field_name": decision.field_name,
                "old_value": decision.old_value,
                "accepted_value": decision.accepted_value,
                "accepted_by": decision.accepted_by,
                "reason": decision.reason,
                "accepted_at": decision.accepted_at.isoformat(),
            }
        )
    return {
        "items": [
            {
                "id": run.id,
                "run_number": run.run_number,
                "status": run.status,
                "reprocess_only": run.reprocess_only,
                "model_name": run.model_name,
                "model_version": run.model_version,
                "prompt_version": run.prompt_version,
                "source_pdf_sha256": run.source_pdf_sha256,
                "error_message": run.error_message,
                "started_at": run.started_at.isoformat() if run.started_at else None,
                "completed_at": run.completed_at.isoformat() if run.completed_at else None,
                "created_at": run.created_at.isoformat(),
                "result_data": run.result_data,
                "accepted_fields": decisions_by_run.get(run.id, []),
            }
            for run in runs
        ]
    }


@router.post("/{case_id}/extraction-runs/reprocess", status_code=202)
async def reprocess_extraction(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    await get_authorized_case(db, case_id, user)
    case = (
        await db.execute(select(Case).where(Case.id == case_id).with_for_update())
    ).scalars().one()
    latest_run = (
        await db.execute(
            select(ExtractionRun)
            .where(ExtractionRun.case_id == case.id)
            .order_by(ExtractionRun.run_number.desc())
            .limit(1)
        )
    ).scalars().first()
    reprocess_only = case.status == CaseStatus.PENDING_REVIEW
    retry_failed_initial = (
        case.status == CaseStatus.PROCESSING
        and latest_run is not None
        and latest_run.status == "failed"
        and not latest_run.reprocess_only
    )
    if not reprocess_only and not retry_failed_initial:
        raise HTTPException(status_code=409, detail="Only reviewable or failed cases can be reprocessed")
    if retry_failed_initial:
        directive_count = await db.scalar(
            select(func.count(Directive.id)).where(Directive.case_id == case.id)
        )
        if directive_count:
            raise HTTPException(status_code=409, detail="Failed case already has directives; contact a reviewer")
    active_run = await db.scalar(
        select(ExtractionRun.id).where(
            ExtractionRun.case_id == case.id,
            ExtractionRun.status.in_(("queued", "running")),
        )
    )
    if active_run is not None:
        raise HTTPException(status_code=409, detail="An extraction run is already in progress")
    try:
        run = await create_extraction_run(
            db,
            case,
            triggered_by=user.id,
            reprocess_only=reprocess_only,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="A concurrent extraction run was created") from exc
    launch_processing_task(
        case.id,
        run_id=run.id,
        triggered_by=user.id,
    )
    return {"id": run.id, "run_number": run.run_number, "status": run.status}


@router.post("/{case_id}/extraction-runs/{run_id}/accept-field")
async def accept_extraction_field(
    case_id: str,
    run_id: str,
    payload: ExtractionFieldAcceptRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    case = await get_authorized_case(db, case_id, user)
    locked_case = (
        await db.execute(select(Case).where(Case.id == case.id).with_for_update())
    ).scalars().one()
    if locked_case.status != CaseStatus.PENDING_REVIEW:
        raise HTTPException(status_code=409, detail="Extraction corrections are closed for this case")

    run = await db.get(ExtractionRun, run_id)
    if run is None or run.case_id != locked_case.id or run.status != "succeeded":
        raise HTTPException(status_code=404, detail="Completed extraction run not found")
    directives = (
        await db.execute(
            select(Directive)
            .where(
                Directive.id == payload.directive_id,
                Directive.case_id == locked_case.id,
            )
            .with_for_update()
        )
    ).scalars().first()
    if directives is None:
        raise HTTPException(status_code=404, detail="Directive not found")
    if directives.status != DirectiveStatus.PENDING_REVIEW:
        raise HTTPException(status_code=409, detail="Only pending directives can accept extraction fields")

    candidates = (run.result_data or {}).get("directives")
    if not isinstance(candidates, list) or payload.candidate_index >= len(candidates):
        raise HTTPException(status_code=422, detail="Extraction candidate index is out of range")
    candidate = candidates[payload.candidate_index]
    if not isinstance(candidate, dict) or payload.field_name not in _EXTRACTION_FIELDS:
        raise HTTPException(status_code=422, detail="Extraction field is unavailable")
    value = candidate.get(payload.field_name)
    if payload.field_name == "deadline":
        try:
            value = date.fromisoformat(value) if value else None
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Candidate deadline is invalid") from exc
    elif payload.field_name in ("confidence_score", "legal_confidence"):
        if value is not None and (
            not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 1
        ):
            raise HTTPException(status_code=422, detail="Candidate confidence is invalid")
        if value is not None:
            value = float(value)
    elif payload.field_name in ("requires_human_review", "is_enforceable"):
        if not isinstance(value, bool):
            raise HTTPException(status_code=422, detail="Candidate boolean field is invalid")
    elif payload.field_name in ("directive_text", "owner_designation"):
        if not isinstance(value, str) or len(value.strip()) < 3:
            raise HTTPException(status_code=422, detail="Candidate text field is invalid")
        value = value.strip()
    elif value is not None and not isinstance(value, str):
        raise HTTPException(status_code=422, detail="Candidate text field is invalid")

    prior_decision = await db.scalar(
        select(ExtractionFieldDecision.id).where(
            ExtractionFieldDecision.run_id == run.id,
            ExtractionFieldDecision.directive_id == directives.id,
            ExtractionFieldDecision.field_name == payload.field_name,
        )
    )
    if prior_decision is not None:
        raise HTTPException(status_code=409, detail="This field was already accepted from this run")

    old_value = getattr(directives, payload.field_name)
    old_serialized = old_value.isoformat() if isinstance(old_value, date) else old_value
    new_serialized = value.isoformat() if isinstance(value, date) else value
    db.add(
        ExtractionFieldDecision(
            run_id=run.id,
            directive_id=directives.id,
            field_name=payload.field_name,
            old_value=old_serialized,
            accepted_value=new_serialized,
            accepted_by=user.id,
            reason=payload.reason,
            accepted_at=datetime.now(timezone.utc),
        )
    )
    setattr(directives, payload.field_name, value)
    if payload.field_name == "deadline":
        directives.risk_level = compute_risk(directives, datetime.now(timezone.utc).date())
    await append_audit_log(
        db,
        table_name="directives",
        record_id=directives.id,
        action=AuditAction.UPDATED,
        officer_id=user.id,
        officer_name=user.name,
        old_value={payload.field_name: old_serialized},
        new_value={
            "event": "extraction_field_accepted",
            "run_id": run.id,
            "field": payload.field_name,
            "value": new_serialized,
            "reason": payload.reason,
        },
    )
    try:
        await db.commit()
    except (IntegrityError, StaleDataError) as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Directive changed concurrently; reload and retry") from exc
    return {
        "ok": True,
        "directive_id": directives.id,
        "field": payload.field_name,
        "value": new_serialized,
    }


@router.get("/{case_id}", response_model=CaseDetailResponse)
async def case_detail(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CaseDetailResponse:
    case = await get_authorized_case(db, case_id, user)
    query = select(Directive).where(Directive.case_id == case.id)
    if user.role == UserRole.OFFICER:
        query = query.where(func.lower(Directive.owner_department) == user.department.lower())
    directives = (await db.execute(query.order_by(Directive.id))).scalars().all()
    record_ids = [case.id] + [directive.id for directive in directives]
    logs = (
        await db.execute(
            select(AuditLog)
            .where(AuditLog.record_id.in_(record_ids))
            .order_by(AuditLog.timestamp.desc())
            .limit(2000)
        )
    ).scalars().all()

    return CaseDetailResponse(
        id=case.id,
        case_number=case.case_number,
        court_name=case.court_name,
        judgment_date=case.judgment_date,
        status=case.status,
        directives=[DirectiveOut.model_validate(d, from_attributes=True) for d in directives],
        audit_logs=[
            {
                "id": str(log.id),
                "table_name": log.table_name,
                "record_id": str(log.record_id),
                "action": log.action.value,
                "officer_name": log.officer_name,
                "timestamp": log.timestamp.isoformat(),
                "old_value": log.old_value,
                "new_value": log.new_value,
                "ip_address": log.ip_address,
            }
            for log in logs
        ],
    )
