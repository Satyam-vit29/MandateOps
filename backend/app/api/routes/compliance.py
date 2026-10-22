import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.config import settings
from app.database import get_db
from app.models.audit_log import AuditAction
from app.models.case import Case
from app.models.compliance_history import (
    DeadlineAmendment,
    DeadlineDecision,
    EvidenceDecision,
    EvidenceSubmission,
)
from app.models.directive import Directive, DirectiveStatus
from app.models.user import User, UserRole
from app.schemas.directive import DeadlineAmendmentIn, DeadlineDecisionIn, EvidenceDecisionIn
from app.security import get_current_user, require_roles
from app.services.audit_service import append_audit_log
from app.services.authorization import get_authorized_directive
from app.services.directive_lifecycle import transition_directive
from app.services.risk_calculator import compute_risk


router = APIRouter(prefix="/api", tags=["compliance"])
MAX_EVIDENCE_BYTES = 25 * 1024 * 1024


def _history_file_path(stored_path: str) -> Path:
    root = Path(settings.storage_path).resolve() / "evidence"
    path = Path(stored_path).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Evidence file not found")
    return path


def _require_text(value: str, field: str) -> str:
    normalized = value.strip()
    if len(normalized) < 3:
        raise HTTPException(status_code=422, detail=f"{field} must contain at least 3 non-whitespace characters")
    return normalized


@router.post("/directives/{directive_id}/evidence")
async def submit_evidence(
    directive_id: str,
    file: UploadFile = File(...),
    reason: str = Form(..., min_length=3, max_length=2000),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.OFFICER, UserRole.ADMIN)),
) -> dict:
    await get_authorized_directive(db, directive_id, user)
    directive = (
        await db.execute(select(Directive).where(Directive.id == directive_id).with_for_update())
    ).scalars().first()
    if directive is None:
        raise HTTPException(status_code=404, detail="Directive not found")
    await get_authorized_directive(db, directive_id, user)
    if directive.status != DirectiveStatus.IN_PROGRESS:
        raise HTTPException(status_code=409, detail="Evidence can only be submitted for an in-progress directive")
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF evidence is allowed")
    body = await file.read(MAX_EVIDENCE_BYTES + 1)
    if len(body) > MAX_EVIDENCE_BYTES:
        raise HTTPException(status_code=400, detail="Evidence file exceeds the 25MB limit")
    if not body.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF")

    digest = hashlib.sha256(body).hexdigest()
    duplicate = await db.scalar(
        select(EvidenceSubmission.id).where(
            EvidenceSubmission.directive_id == directive.id,
            EvidenceSubmission.sha256 == digest,
        )
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="This evidence file was already submitted for the directive")

    previous_sequence = await db.scalar(
        select(EvidenceSubmission.sequence)
        .where(EvidenceSubmission.directive_id == directive.id)
        .order_by(EvidenceSubmission.sequence.desc())
        .limit(1)
    )
    sequence = (previous_sequence or 0) + 1
    now = datetime.now(timezone.utc)
    storage = Path(settings.storage_path).resolve() / "evidence"
    storage.mkdir(parents=True, exist_ok=True)
    submission_id = str(uuid.uuid4())
    path = storage / f"{submission_id}.pdf"
    filename = Path(file.filename or "evidence.pdf").name[:255] or "evidence.pdf"
    path.write_bytes(body)

    submission = EvidenceSubmission(
        id=submission_id,
        directive_id=directive.id,
        sequence=sequence,
        submitted_by=user.id,
        submitted_at=now,
        original_filename=filename,
        file_path=str(path),
        sha256=digest,
        size_bytes=len(body),
        media_type="application/pdf",
    )
    db.add(submission)
    try:
        await db.flush()
        await transition_directive(
            db,
            directive,
            user,
            DirectiveStatus.SUBMITTED_FOR_REVIEW,
            _require_text(reason, "Submission reason"),
            evidence_submission=True,
        )
        await append_audit_log(
            db,
            table_name="directives",
            record_id=directive.id,
            action=AuditAction.CREATED,
            officer_id=user.id,
            officer_name=user.name,
            new_value={
                "event": "evidence_submitted",
                "evidence_id": submission.id,
                "sequence": sequence,
                "sha256": digest,
                "size_bytes": len(body),
            },
        )
        await db.commit()
    except (IntegrityError, StaleDataError) as exc:
        await db.rollback()
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail="Submission conflicted with another update; reload and retry") from exc
    except Exception:
        await db.rollback()
        path.unlink(missing_ok=True)
        raise
    return {
        "id": submission.id,
        "directive_id": submission.directive_id,
        "sequence": submission.sequence,
        "sha256": submission.sha256,
        "size_bytes": submission.size_bytes,
        "submitted_at": submission.submitted_at.isoformat(),
    }


@router.get("/evidence/pending")
async def pending_evidence(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    query = (
        select(EvidenceSubmission, Directive, Case)
        .join(Directive, Directive.id == EvidenceSubmission.directive_id)
        .join(Case, Case.id == Directive.case_id)
        .where(
            Directive.status == DirectiveStatus.SUBMITTED_FOR_REVIEW,
            ~select(EvidenceDecision.id)
            .where(EvidenceDecision.submission_id == EvidenceSubmission.id)
            .exists(),
        )
        .order_by(EvidenceSubmission.submitted_at.asc())
    )
    if user.role != UserRole.ADMIN:
        query = query.where(func.lower(Case.department) == user.department.lower())
    rows = (await db.execute(query)).all()
    return {
        "items": [
            {
                "id": submission.id,
                "directive_id": directive.id,
                "directive_text": directive.directive_text,
                "case_id": case.id,
                "case_number": case.case_number,
                "department": case.department,
                "sequence": submission.sequence,
                "original_filename": submission.original_filename,
                "sha256": submission.sha256,
                "size_bytes": submission.size_bytes,
                "submitted_at": submission.submitted_at.isoformat(),
            }
            for submission, directive, case in rows
        ]
    }


@router.get("/directives/{directive_id}/evidence")
async def evidence_history(
    directive_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    directive = await get_authorized_directive(db, directive_id, user)
    rows = (
        await db.execute(
            select(EvidenceSubmission, EvidenceDecision)
            .outerjoin(EvidenceDecision, EvidenceDecision.submission_id == EvidenceSubmission.id)
            .where(EvidenceSubmission.directive_id == directive.id)
            .order_by(EvidenceSubmission.sequence.asc())
        )
    ).all()
    return {
        "items": [
            {
                "id": submission.id,
                "sequence": submission.sequence,
                "original_filename": submission.original_filename,
                "sha256": submission.sha256,
                "size_bytes": submission.size_bytes,
                "submitted_at": submission.submitted_at.isoformat(),
                "action": decision.action if decision else "pending",
                "reason": decision.reason if decision else None,
                "reviewer_id": decision.reviewer_id if decision else None,
                "decided_at": decision.decided_at.isoformat() if decision else None,
            }
            for submission, decision in rows
        ]
    }


@router.get("/evidence/{evidence_id}/pdf")
async def evidence_pdf(
    evidence_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> FileResponse:
    submission = await db.get(EvidenceSubmission, evidence_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="Evidence not found")
    directive = await get_authorized_directive(db, submission.directive_id, user)
    path = _history_file_path(submission.file_path)
    actual_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual_hash != submission.sha256:
        raise HTTPException(status_code=409, detail="Evidence integrity verification failed")
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="evidence-{directive.id}-{submission.sequence}.pdf"'},
    )


@router.post("/evidence/{evidence_id}/decision")
async def decide_evidence(
    evidence_id: str,
    payload: EvidenceDecisionIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    submission = (
        await db.execute(
            select(EvidenceSubmission).where(EvidenceSubmission.id == evidence_id).with_for_update()
        )
    ).scalars().first()
    if submission is None:
        raise HTTPException(status_code=404, detail="Evidence not found")
    directive = await get_authorized_directive(db, submission.directive_id, user)
    directive = (
        await db.execute(select(Directive).where(Directive.id == directive.id).with_for_update())
    ).scalars().one()
    if directive.status != DirectiveStatus.SUBMITTED_FOR_REVIEW:
        raise HTTPException(status_code=409, detail="Directive is not awaiting evidence review")
    existing = await db.scalar(
        select(EvidenceDecision.id).where(EvidenceDecision.submission_id == submission.id)
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Evidence already has a review decision")

    action_target = {
        "approved": DirectiveStatus.COMPLIED,
        "rejected": DirectiveStatus.REJECTED,
        "correction_requested": DirectiveStatus.IN_PROGRESS,
    }[payload.action]
    reason = _require_text(payload.reason, "Decision reason")
    decision = EvidenceDecision(
        submission_id=submission.id,
        reviewer_id=user.id,
        action=payload.action,
        reason=reason,
        decided_at=datetime.now(timezone.utc),
    )
    db.add(decision)
    try:
        await db.flush()
        await transition_directive(
            db,
            directive,
            user,
            action_target,
            reason,
            evidence_approved=payload.action == "approved",
            evidence_decision=True,
        )
        await append_audit_log(
            db,
            table_name="directives",
            record_id=directive.id,
            action=AuditAction.STATUS_CHANGED,
            officer_id=user.id,
            officer_name=user.name,
            new_value={
                "event": "evidence_decision",
                "evidence_id": submission.id,
                "action": payload.action,
                "reason": reason,
                "sha256": submission.sha256,
            },
        )
        await db.commit()
    except (IntegrityError, StaleDataError) as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Evidence was already decided or changed concurrently") from exc
    return {"ok": True, "action": payload.action, "directive_status": directive.status.value}


@router.post("/directives/{directive_id}/deadline-amendments")
async def request_deadline_amendment(
    directive_id: str,
    payload: DeadlineAmendmentIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.OFFICER, UserRole.ADMIN)),
) -> dict:
    await get_authorized_directive(db, directive_id, user)
    directive = (
        await db.execute(select(Directive).where(Directive.id == directive_id).with_for_update())
    ).scalars().first()
    if directive is None:
        raise HTTPException(status_code=404, detail="Directive not found")
    await get_authorized_directive(db, directive_id, user)
    if directive.status == DirectiveStatus.PENDING_REVIEW:
        raise HTTPException(status_code=409, detail="Verify the directive before amending its deadline")
    if payload.change_type != "stay" and payload.proposed_deadline is None:
        raise HTTPException(status_code=422, detail="Only a stay may propose an open-ended deadline")

    pending_request = await db.scalar(
        select(DeadlineAmendment.id)
        .outerjoin(DeadlineDecision, DeadlineDecision.amendment_id == DeadlineAmendment.id)
        .where(
            DeadlineAmendment.directive_id == directive.id,
            DeadlineDecision.id.is_(None),
        )
        .limit(1)
    )
    if pending_request is not None:
        raise HTTPException(status_code=409, detail="A deadline change is already awaiting review")
    now = datetime.now(timezone.utc)
    amendment = DeadlineAmendment(
        directive_id=directive.id,
        previous_deadline=directive.deadline,
        proposed_deadline=payload.proposed_deadline,
        change_type=payload.change_type,
        source=_require_text(payload.source, "Source"),
        basis=_require_text(payload.basis, "Calculation basis"),
        reason=_require_text(payload.reason, "Request reason"),
        proposed_by=user.id,
        proposed_at=now,
    )
    db.add(amendment)
    try:
        await db.flush()
        await append_audit_log(
            db,
            table_name="directives",
            record_id=directive.id,
            action=AuditAction.UPDATED,
            officer_id=user.id,
            officer_name=user.name,
            new_value={
                "event": "deadline_change_requested",
                "amendment_id": amendment.id,
                "previous_deadline": directive.deadline.isoformat() if directive.deadline else None,
                "proposed_deadline": payload.proposed_deadline.isoformat()
                if payload.proposed_deadline
                else None,
                "change_type": amendment.change_type,
                "source": amendment.source,
                "basis": amendment.basis,
                "reason": amendment.reason,
            },
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="A concurrent deadline request was recorded") from exc
    return {"id": amendment.id, "status": "pending_review"}


@router.get("/directives/{directive_id}/deadline-history")
async def deadline_history(
    directive_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    directive = await get_authorized_directive(db, directive_id, user)
    rows = (
        await db.execute(
            select(DeadlineAmendment, DeadlineDecision)
            .outerjoin(DeadlineDecision, DeadlineDecision.amendment_id == DeadlineAmendment.id)
            .where(DeadlineAmendment.directive_id == directive.id)
            .order_by(DeadlineAmendment.proposed_at.asc())
        )
    ).all()
    return {
        "items": [
            {
                "id": amendment.id,
                "previous_deadline": amendment.previous_deadline.isoformat()
                if amendment.previous_deadline
                else None,
                "proposed_deadline": amendment.proposed_deadline.isoformat()
                if amendment.proposed_deadline
                else None,
                "change_type": amendment.change_type,
                "source": amendment.source,
                "basis": amendment.basis,
                "reason": amendment.reason,
                "proposed_by": amendment.proposed_by,
                "proposed_at": amendment.proposed_at.isoformat(),
                "status": decision.action if decision else "pending_review",
                "reviewer_id": decision.reviewer_id if decision else None,
                "decision_reason": decision.reason if decision else None,
                "decided_at": decision.decided_at.isoformat() if decision else None,
            }
            for amendment, decision in rows
        ]
    }


@router.get("/deadline-amendments/pending")
async def pending_deadline_amendments(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    query = (
        select(DeadlineAmendment, Directive, Case)
        .join(Directive, Directive.id == DeadlineAmendment.directive_id)
        .join(Case, Case.id == Directive.case_id)
        .where(
            ~select(DeadlineDecision.id)
            .where(DeadlineDecision.amendment_id == DeadlineAmendment.id)
            .exists()
        )
        .order_by(DeadlineAmendment.proposed_at.asc())
    )
    if user.role != UserRole.ADMIN:
        query = query.where(func.lower(Case.department) == user.department.lower())
    rows = (await db.execute(query)).all()
    return {
        "items": [
            {
                "id": amendment.id,
                "directive_id": directive.id,
                "directive_text": directive.directive_text,
                "case_id": case.id,
                "case_number": case.case_number,
                "current_deadline": amendment.previous_deadline.isoformat()
                if amendment.previous_deadline
                else None,
                "proposed_deadline": amendment.proposed_deadline.isoformat()
                if amendment.proposed_deadline
                else None,
                "change_type": amendment.change_type,
                "source": amendment.source,
                "basis": amendment.basis,
                "request_reason": amendment.reason,
                "proposed_at": amendment.proposed_at.isoformat(),
            }
            for amendment, directive, case in rows
        ]
    }


@router.post("/deadline-amendments/{amendment_id}/decision")
async def decide_deadline_amendment(
    amendment_id: str,
    payload: DeadlineDecisionIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    amendment = (
        await db.execute(
            select(DeadlineAmendment).where(DeadlineAmendment.id == amendment_id).with_for_update()
        )
    ).scalars().first()
    if amendment is None:
        raise HTTPException(status_code=404, detail="Deadline amendment not found")
    directive = await get_authorized_directive(db, amendment.directive_id, user)
    directive = (
        await db.execute(select(Directive).where(Directive.id == directive.id).with_for_update())
    ).scalars().one()
    existing = await db.scalar(
        select(DeadlineDecision.id).where(DeadlineDecision.amendment_id == amendment.id)
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Deadline amendment already has a decision")

    reason = _require_text(payload.reason, "Decision reason")
    now = datetime.now(timezone.utc)
    decision = DeadlineDecision(
        amendment_id=amendment.id,
        reviewer_id=user.id,
        action=payload.action,
        reason=reason,
        decided_at=now,
    )
    db.add(decision)
    try:
        await db.flush()
        old_deadline = directive.deadline
        if payload.action == "approved":
            directive.deadline = amendment.proposed_deadline
            directive.deadline_basis = amendment.basis
            directive.requires_human_review = amendment.proposed_deadline is None
            directive.risk_level = compute_risk(directive, now.date())
        await append_audit_log(
            db,
            table_name="directives",
            record_id=directive.id,
            action=AuditAction.UPDATED,
            officer_id=user.id,
            officer_name=user.name,
            old_value={"deadline": old_deadline.isoformat() if old_deadline else None},
            new_value={
                "event": f"deadline_change_{payload.action}",
                "amendment_id": amendment.id,
                "deadline": directive.deadline.isoformat() if directive.deadline else None,
                "risk_level": directive.risk_level.value if directive.risk_level else None,
                "reason": reason,
            },
        )
        await db.commit()
    except (IntegrityError, StaleDataError) as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Deadline amendment was decided concurrently") from exc
    return {"ok": True, "action": payload.action}
