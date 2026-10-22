from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone
from textwrap import wrap

import fitz
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.case import Case, CaseStatus
from app.models.compliance_history import EvidenceDecision, EvidenceSubmission
from app.models.directive import Directive, DirectiveStatus, RiskLevel
from app.models.user import User, UserRole


ACTIVE_STATUSES = (
    DirectiveStatus.VERIFIED,
    DirectiveStatus.IN_PROGRESS,
    DirectiveStatus.SUBMITTED_FOR_REVIEW,
    DirectiveStatus.REJECTED,
    DirectiveStatus.DISPUTED,
)


def _scope_query(query, user: User):
    if user.role == UserRole.ADMIN:
        return query
    if user.role == UserRole.REVIEWER:
        return query.where(func.lower(Case.department) == user.department.lower())
    if user.role == UserRole.OFFICER:
        return query.where(func.lower(Directive.owner_department) == user.department.lower())
    if user.role == UserRole.UPLOADER:
        return query.where(Case.uploaded_by == user.id)
    return query.where(False)


async def build_accountability_report(
    db: AsyncSession,
    user: User,
    *,
    department: str | None = None,
    risk_level: RiskLevel | None = None,
    deadline_from: date | None = None,
    deadline_to: date | None = None,
    as_of: datetime | None = None,
) -> dict:
    as_of = as_of or datetime.now(timezone.utc)
    report_date = as_of.date()
    unresolved = (
        select(
            EvidenceSubmission.directive_id.label("directive_id"),
            func.count(EvidenceSubmission.id).label("unresolved_count"),
        )
        .outerjoin(
            EvidenceDecision,
            EvidenceDecision.submission_id == EvidenceSubmission.id,
        )
        .where(EvidenceDecision.id.is_(None))
        .group_by(EvidenceSubmission.directive_id)
        .subquery()
    )
    query = (
        select(Directive, Case, func.coalesce(unresolved.c.unresolved_count, 0))
        .join(Case, Case.id == Directive.case_id)
        .outerjoin(unresolved, unresolved.c.directive_id == Directive.id)
        .where(Directive.status.in_(ACTIVE_STATUSES))
    )
    query = _scope_query(query, user)
    if department:
        query = query.where(
            func.lower(func.coalesce(Directive.owner_department, Case.department))
            == department.lower()
        )
    if risk_level:
        query = query.where(Directive.risk_level == risk_level)
    if deadline_from:
        query = query.where(Directive.deadline >= deadline_from)
    if deadline_to:
        query = query.where(Directive.deadline <= deadline_to)
    data = (await db.execute(query.order_by(Directive.deadline, Directive.id))).all()

    groups: dict[str, dict] = {}
    details: list[dict] = []
    for directive, case, unresolved_count in data:
        owner_department = directive.owner_department or case.department or "Unassigned"
        group = groups.setdefault(
            owner_department,
            {
                "department": owner_department,
                "overdue_count": 0,
                "upcoming_count": 0,
                "unresolved_evidence_count": 0,
                "verification_waiting_hours": [],
            },
        )
        if directive.deadline and directive.deadline < report_date:
            group["overdue_count"] += 1
        elif directive.deadline and directive.deadline <= report_date + timedelta(days=30):
            group["upcoming_count"] += 1
        group["unresolved_evidence_count"] += int(unresolved_count)
        details.append(
            {
                "department": owner_department,
                "directive_id": directive.id,
                "directive_text": directive.directive_text,
                "deadline": directive.deadline.isoformat() if directive.deadline else None,
                "risk_level": directive.risk_level.value if directive.risk_level else None,
                "status": directive.status.value,
                "unresolved_evidence_count": int(unresolved_count),
                "case_id": case.id,
                "case_number": case.case_number,
                "court_name": case.court_name,
                "case_url": f"/cases/{case.id}",
            }
        )

    pending_query = select(Case).where(Case.status == CaseStatus.PENDING_REVIEW)
    if user.role == UserRole.ADMIN:
        pass
    elif user.role == UserRole.REVIEWER:
        pending_query = pending_query.where(
            func.lower(Case.department) == user.department.lower()
        )
    elif user.role == UserRole.OFFICER:
        pending_query = pending_query.where(
            Case.id.in_(
                select(Directive.case_id).where(
                    func.lower(Directive.owner_department) == user.department.lower()
                )
            )
        )
    elif user.role == UserRole.UPLOADER:
        pending_query = pending_query.where(Case.uploaded_by == user.id)
    if department:
        pending_query = pending_query.where(
            func.lower(Case.department) == department.lower()
        )
    pending_cases = (await db.execute(pending_query)).scalars().all()
    waiting_by_department: dict[str, list[float]] = {}
    for pending_case in pending_cases:
        key = pending_case.department or "Unassigned"
        uploaded_at = pending_case.upload_timestamp
        if uploaded_at.tzinfo is None and as_of.tzinfo is not None:
            uploaded_at = uploaded_at.replace(tzinfo=as_of.tzinfo)
        hours = max(
            0.0,
            (as_of - uploaded_at).total_seconds() / 3600,
        )
        waiting_by_department.setdefault(key, []).append(hours)
        groups.setdefault(
            key,
            {
                "department": key,
                "overdue_count": 0,
                "upcoming_count": 0,
                "unresolved_evidence_count": 0,
                "verification_waiting_hours": [],
            },
        )
    for group in groups.values():
        key = group["department"]
        values = waiting_by_department.get(key, [])
        group["verification_waiting_hours"] = (
            round(sum(values) / len(values), 1) if values else None
        )

    return {
        "as_of": as_of.isoformat(),
        "departments": sorted(groups.values(), key=lambda item: item["department"].casefold()),
        "items": details,
    }


def report_csv(report: dict) -> bytes:
    output = io.StringIO(newline="")
    columns = (
        "as_of",
        "record_type",
        "department",
        "overdue_count",
        "upcoming_count",
        "verification_waiting_hours",
        "unresolved_evidence_count",
        "case_number",
        "court_name",
        "directive_id",
        "directive_text",
        "deadline",
        "risk_level",
        "status",
        "case_url",
    )
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for group in report["departments"]:
        values = {
            "as_of": report["as_of"],
            "record_type": "department_summary",
            "department": group["department"],
            "overdue_count": group["overdue_count"],
            "upcoming_count": group["upcoming_count"],
            "verification_waiting_hours": group["verification_waiting_hours"],
            "unresolved_evidence_count": group["unresolved_evidence_count"],
        }
        writer.writerow({key: _spreadsheet_safe(value) for key, value in values.items()})
    for item in report["items"]:
        values = {
            "as_of": report["as_of"],
            "record_type": "directive",
            "department": item["department"],
            "case_number": item["case_number"],
            "court_name": item["court_name"],
            "directive_id": item["directive_id"],
            "directive_text": item["directive_text"],
            "deadline": item["deadline"],
            "risk_level": item["risk_level"],
            "status": item["status"],
            "unresolved_evidence_count": item["unresolved_evidence_count"],
            "case_url": item["case_url"],
        }
        writer.writerow(
            {
                key: _spreadsheet_safe(values.get(key, ""))
                for key in columns
            }
        )
    return output.getvalue().encode("utf-8-sig")


def _spreadsheet_safe(value: object) -> object:
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def report_pdf(report: dict) -> bytes:
    document = fitz.open()
    page = document.new_page()
    y = 48

    def write_line(text: str, *, size: int = 9, bold: bool = False) -> None:
        nonlocal page, y
        lines = wrap(text, width=110, break_long_words=True, break_on_hyphens=False) or [""]
        for line in lines:
            if y > 780:
                page = document.new_page()
                y = 48
            page.insert_text((42, y), line, fontsize=size, fontname="hebo" if bold else "helv")
            y += size + 7

    write_line("AadeshPaalan Department Accountability Report", size=15, bold=True)
    write_line(f"As of: {report['as_of']}", size=10)
    write_line("Department summary", size=12, bold=True)
    for row in report["departments"]:
        write_line(
            f"{row['department']}: overdue={row['overdue_count']}, "
            f"upcoming={row['upcoming_count']}, "
            f"avg verification wait (hours)={row['verification_waiting_hours']}, "
            f"unresolved evidence={row['unresolved_evidence_count']}"
        )
    write_line("Directive details", size=12, bold=True)
    for item in report["items"]:
        write_line(
            f"{item['department']} | {item['case_number']} | "
            f"deadline={item['deadline'] or 'none'} | risk={item['risk_level'] or 'none'}"
        )
        write_line(f"Directive: {item['directive_text']}")
        link_text = f"Open case: {settings.dashboard_base_url.rstrip('/')}{item['case_url']}"
        link_top = y - 10
        write_line(link_text)
        page.insert_link(
            {
                "kind": fitz.LINK_URI,
                "from": fitz.Rect(42, link_top, 590, link_top + 16),
                "uri": f"{settings.dashboard_base_url.rstrip('/')}{item['case_url']}",
            }
        )
    return document.tobytes()
