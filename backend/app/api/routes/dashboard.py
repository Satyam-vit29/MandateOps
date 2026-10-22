from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.case import Case, CaseStatus
from app.models.directive import Directive, DirectiveStatus, RiskLevel
from app.models.user import User, UserRole
from app.security import get_current_user
from app.services.accountability_report import (
    build_accountability_report,
    report_csv,
    report_pdf,
)


router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])
_ACTIVE_DIRECTIVE_STATUSES = (
    DirectiveStatus.VERIFIED,
    DirectiveStatus.IN_PROGRESS,
    DirectiveStatus.SUBMITTED_FOR_REVIEW,
    DirectiveStatus.REJECTED,
    DirectiveStatus.DISPUTED,
)


def _apply_scope(query, user: User):
    if user.role == UserRole.ADMIN:
        return query
    if user.role == UserRole.UPLOADER:
        return query.where(Case.uploaded_by == user.id)
    if user.role == UserRole.REVIEWER:
        return query.where(func.lower(Case.department) == user.department.lower())
    if user.role == UserRole.OFFICER:
        return query.where(func.lower(Directive.owner_department) == user.department.lower())
    return query.where(False)


@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    case_query = select(func.count(Case.id)).where(Case.status.in_([CaseStatus.VERIFIED, CaseStatus.ACTIVE]))
    if user.role == UserRole.UPLOADER:
        case_query = case_query.where(Case.uploaded_by == user.id)
    elif user.role == UserRole.REVIEWER:
        case_query = case_query.where(func.lower(Case.department) == user.department.lower())
    elif user.role == UserRole.OFFICER:
        case_query = case_query.where(
            Case.id.in_(
                select(Directive.case_id).where(
                    func.lower(Directive.owner_department) == user.department.lower()
                )
            )
        )
    elif user.role != UserRole.ADMIN:
        case_query = case_query.where(False)
    total_active_cases = (await db.execute(case_query)).scalar_one()

    risk_rows = (
        await db.execute(
            _apply_scope(
                select(Directive.risk_level, func.count(Directive.id))
                .join(Case, Case.id == Directive.case_id)
                .where(Directive.status.in_(_ACTIVE_DIRECTIVE_STATUSES))
                .group_by(Directive.risk_level),
                user,
            )
        )
    ).all()
    counts = {level: count for level, count in risk_rows}

    return {
        "total_active_cases": int(total_active_cases),
        "overdue_count": int(counts.get(RiskLevel.OVERDUE, 0)),
        "critical_count": int(counts.get(RiskLevel.CRITICAL, 0)),
        "due_soon_count": int(counts.get(RiskLevel.DUE_SOON, 0)),
        "watch_count": int(counts.get(RiskLevel.WATCH, 0)),
        "compliant_count": int(counts.get(RiskLevel.COMPLIANT, 0)),
    }


@router.get("/directives")
async def directives(
    risk_level: RiskLevel | None = None,
    department: str | None = None,
    deadline_from: date | None = None,
    deadline_to: date | None = None,
    page: int = 1,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    limit = max(1, min(200, limit))
    page = max(1, page)
    q = (
        select(Directive, Case)
        .join(Case, Case.id == Directive.case_id)
        .where(Directive.status.in_(_ACTIVE_DIRECTIVE_STATUSES))
    )
    q = _apply_scope(q, user)
    if risk_level is not None:
        q = q.where(Directive.risk_level == risk_level)
    if department:
        q = q.where(Directive.owner_department == department)
    if deadline_from:
        q = q.where(Directive.deadline >= deadline_from)
    if deadline_to:
        q = q.where(Directive.deadline <= deadline_to)

    q = q.order_by(
        case(
            (Directive.risk_level == RiskLevel.OVERDUE, 0),
            (Directive.risk_level == RiskLevel.CRITICAL, 1),
            (Directive.risk_level == RiskLevel.DUE_SOON, 2),
            (Directive.risk_level == RiskLevel.WATCH, 3),
            (Directive.risk_level == RiskLevel.COMPLIANT, 4),
            (Directive.risk_level == RiskLevel.ARCHIVED_UNVERIFIED, 6),
            else_=5,
        ),
        Directive.deadline.asc().nulls_last(),
    )
    rows = (await db.execute(q.offset((page - 1) * limit).limit(limit))).all()
    items = [
        {
            "case_id": str(case_record.id),
            "case_number": case_record.case_number,
            "court_name": case_record.court_name,
            "directive": {
                "id": str(directive.id),
                "case_id": str(directive.case_id),
                "directive_text": directive.directive_text,
                "source_paragraph": directive.source_paragraph,
                "confidence_score": directive.confidence_score,
                "owner_designation": directive.owner_designation,
                "owner_department": directive.owner_department,
                "deadline": directive.deadline.isoformat() if directive.deadline else None,
                "deadline_basis": directive.deadline_basis,
                "status": directive.status.value,
                "risk_level": directive.risk_level.value if directive.risk_level else None,
                "requires_human_review": directive.requires_human_review,
                "directive_type": directive.directive_type,
                "is_enforceable": directive.is_enforceable,
                "legal_confidence": directive.legal_confidence,
                "deadline_convention": directive.deadline_convention,
                "verified_by": directive.verified_by,
                "verified_at": directive.verified_at.isoformat() if directive.verified_at else None,
                "notes": directive.notes,
            },
        }
        for directive, case_record in rows
    ]
    return {"items": items, "page": page, "limit": limit}


@router.get("/accountability")
async def department_accountability(
    department: str | None = None,
    risk_level: RiskLevel | None = None,
    deadline_from: date | None = None,
    deadline_to: date | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    return await build_accountability_report(
        db,
        user,
        department=department,
        risk_level=risk_level,
        deadline_from=deadline_from,
        deadline_to=deadline_to,
    )


@router.get("/accountability/export.csv")
async def export_accountability_csv(
    department: str | None = None,
    risk_level: RiskLevel | None = None,
    deadline_from: date | None = None,
    deadline_to: date | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    report = await build_accountability_report(
        db,
        user,
        department=department,
        risk_level=risk_level,
        deadline_from=deadline_from,
        deadline_to=deadline_to,
    )
    return Response(
        content=report_csv(report),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="department-accountability.csv"'},
    )


@router.get("/accountability/export.pdf")
async def export_accountability_pdf(
    department: str | None = None,
    risk_level: RiskLevel | None = None,
    deadline_from: date | None = None,
    deadline_to: date | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    report = await build_accountability_report(
        db,
        user,
        department=department,
        risk_level=risk_level,
        deadline_from=deadline_from,
        deadline_to=deadline_to,
    )
    return Response(
        content=report_pdf(report),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="department-accountability.pdf"'},
    )
