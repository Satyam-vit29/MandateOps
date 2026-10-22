from __future__ import annotations

import asyncio
import hashlib
import logging
import smtplib
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.audit_log import AuditAction
from app.models.case import Case
from app.models.directive import Directive, DirectiveStatus
from app.models.operations import ReminderDelivery
from app.models.user import User, UserRole
from app.services.audit_service import append_audit_log


log = logging.getLogger(__name__)
SYSTEM_ACTOR_EMAIL = "system@aadeshpaalan"
MILESTONES = (30, 14, 7, 3, 0)
_REMINDER_STATUSES = (
    DirectiveStatus.VERIFIED,
    DirectiveStatus.IN_PROGRESS,
    DirectiveStatus.SUBMITTED_FOR_REVIEW,
    DirectiveStatus.REJECTED,
    DirectiveStatus.DISPUTED,
)


def _build_email(*, recipient: str, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["To"] = recipient
    msg["From"] = settings.nic_smtp_user or "alerts@karnataka.gov.in"
    msg["Subject"] = subject
    msg.set_content(body)
    return msg


def _send_email(message: EmailMessage) -> None:
    if not (
        settings.nic_smtp_host
        and settings.nic_smtp_port
        and settings.nic_smtp_user
        and settings.nic_smtp_pass
    ):
        raise RuntimeError("SMTP settings are not configured.")
    with smtplib.SMTP(settings.nic_smtp_host, int(settings.nic_smtp_port), timeout=20) as smtp:
        smtp.starttls()
        smtp.login(settings.nic_smtp_user, settings.nic_smtp_pass)
        smtp.send_message(message)


def _dedupe_key(
    directive: Directive,
    deadline: date,
    milestone: int,
    recipient: str | None,
) -> str:
    stable = f"{directive.id}|{deadline.isoformat()}|{milestone}|{recipient or 'unmapped'}"
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()


async def _owner_recipient(
    db: AsyncSession,
    directive: Directive,
    case: Case,
) -> User | None:
    query = select(User).where(
        User.is_active.is_(True),
        User.role == UserRole.OFFICER,
        User.designation == directive.owner_designation,
        func.lower(User.department) == case.department.lower(),
    )
    return (await db.execute(query.order_by(User.id).limit(1))).scalars().first()


async def _escalation_recipients(db: AsyncSession, case: Case) -> list[User]:
    allowed_roles = {UserRole.REVIEWER.value, UserRole.ADMIN.value}
    configured = {
        value.strip().lower()
        for value in settings.reminder_escalation_roles.split(",")
        if value.strip()
    }
    roles = [
        role
        for role in (UserRole.REVIEWER, UserRole.ADMIN)
        if role.value in configured and role.value in allowed_roles
    ]
    if not roles:
        return []
    query = select(User).where(User.is_active.is_(True), User.role.in_(roles))
    query = query.where(
        (User.role == UserRole.ADMIN)
        | (func.lower(User.department) == case.department.lower())
    )
    return list((await db.execute(query.order_by(User.role, User.email))).scalars().all())


async def _cancel_obsolete(
    db: AsyncSession,
    directive: Directive,
    current_deadline: date | None,
    now: datetime,
) -> None:
    query = select(ReminderDelivery).where(
        ReminderDelivery.directive_id == directive.id,
        ReminderDelivery.status.in_(("sending", "failed")),
    )
    deliveries = (await db.execute(query)).scalars().all()
    is_closed = directive.status == DirectiveStatus.COMPLIED
    for delivery in deliveries:
        if is_closed or delivery.deadline_snapshot != current_deadline:
            delivery.status = "cancelled"
            delivery.cancelled_at = now
            delivery.failure_reason = "Cancelled because the directive deadline or status changed"
    if deliveries:
        await db.flush()


async def _deliver_once(
    *,
    db: AsyncSession,
    directive: Directive,
    case: Case,
    recipient: User | None,
    milestone: int,
    today: date,
    actor: User,
    dashboard_case_url: str,
    escalation: bool = False,
) -> bool:
    assert directive.deadline is not None
    email = recipient.email if recipient else None
    dedupe_key = _dedupe_key(directive, directive.deadline, milestone, email)
    prior = (
        await db.execute(
            select(ReminderDelivery)
            .where(ReminderDelivery.dedupe_key == dedupe_key)
            .order_by(ReminderDelivery.attempt_number.desc())
        )
    ).scalars().all()
    if prior and prior[0].status == "sending":
        started = prior[0].attempted_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if started < datetime.now(timezone.utc) - timedelta(minutes=20):
            prior[0].status = "failed"
            prior[0].failure_reason = "Delivery worker stopped before recording an outcome"
            await db.commit()
            prior[0].status = "failed"
    if prior and prior[0].status == "failed":
        if prior[0].attempt_number >= max(1, settings.reminder_max_attempts):
            return False
        failed_at = prior[0].attempted_at
        if failed_at.tzinfo is None:
            failed_at = failed_at.replace(tzinfo=timezone.utc)
        if failed_at > datetime.now(timezone.utc) - timedelta(
            seconds=max(30, settings.reminder_retry_backoff_seconds)
        ):
            return False
    if prior and prior[0].status in ("sending", "sent", "cancelled"):
        return False
    attempt_number = (prior[0].attempt_number if prior else 0) + 1
    delivery = ReminderDelivery(
        directive_id=directive.id,
        dedupe_key=dedupe_key,
        milestone_days_before=milestone,
        deadline_snapshot=directive.deadline,
        recipient=email,
        recipient_role=recipient.role.value if recipient else "officer",
        attempt_number=attempt_number,
        status="sending",
        attempted_at=datetime.now(timezone.utc),
    )
    db.add(delivery)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        log.info("Reminder already claimed for directive %s", directive.id)
        return False

    await db.refresh(directive)
    if (
        directive.deadline != delivery.deadline_snapshot
        or directive.status not in _REMINDER_STATUSES
    ):
        delivery.status = "cancelled"
        delivery.cancelled_at = datetime.now(timezone.utc)
        delivery.failure_reason = "Cancelled because the directive changed before delivery"
        await db.commit()
        return False

    if recipient is not None:
        current_recipient = await db.get(User, recipient.id, populate_existing=True)
        authorized = current_recipient is not None and current_recipient.is_active
        if authorized and escalation:
            roles = {
                role.strip().lower()
                for role in settings.reminder_escalation_roles.split(",")
            }
            authorized = (
                current_recipient.role.value in roles
                and current_recipient.role in (UserRole.REVIEWER, UserRole.ADMIN)
                and (
                    current_recipient.role == UserRole.ADMIN
                    or current_recipient.department.casefold() == case.department.casefold()
                )
            )
        elif authorized:
            authorized = (
                current_recipient.role == UserRole.OFFICER
                and current_recipient.designation == directive.owner_designation
                and current_recipient.department.casefold() == case.department.casefold()
            )
        if not authorized or current_recipient.email != email:
            delivery.status = "cancelled"
            delivery.cancelled_at = datetime.now(timezone.utc)
            delivery.failure_reason = "Recipient authorization changed before delivery"
            await db.commit()
            return False
        recipient = current_recipient

    error: str | None = None
    sent_at: datetime | None = None
    if recipient is None:
        error = f"No active officer mapped to {directive.owner_designation} in {case.department}"
    else:
        subject = (
            f"[AadeshPaalan] {case.case_number} — "
            f"{'Escalation' if escalation else f'Deadline T-{milestone}'}"
        )
        body = (
            f"Case: {case.case_number} ({case.court_name})\n"
            f"Directive: {directive.directive_text}\n"
            f"Deadline: {directive.deadline.isoformat()}\n"
            f"Days remaining: {(directive.deadline - today).days}\n"
            f"Risk level: {directive.risk_level}\n"
            f"Link: {dashboard_case_url}\n\n"
            f"Recipient: {recipient.name} — {recipient.designation}\n"
        )
        try:
            await asyncio.to_thread(
                _send_email,
                _build_email(recipient=recipient.email, subject=subject, body=body),
            )
            sent_at = datetime.now(timezone.utc)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:2000]
            log.warning(
                "Reminder delivery failed for directive %s recipient %s: %s",
                directive.id,
                recipient.email,
                error,
            )

    delivery.status = "sent" if error is None else "failed"
    delivery.failure_reason = error
    delivery.delivered_at = sent_at
    await append_audit_log(
        db,
        table_name="directives",
        record_id=directive.id,
        action=AuditAction.ALERT_SENT if error is None else AuditAction.UPDATED,
        officer_id=actor.id,
        officer_name=actor.name,
        new_value={
            "event": "reminder_delivery",
            "delivery_id": delivery.id,
            "milestone_days_before": milestone,
            "recipient": email,
            "recipient_role": delivery.recipient_role,
            "attempt_number": attempt_number,
            "status": delivery.status,
            "failure_reason": error,
        },
    )
    await db.commit()
    return error is None


async def send_deadline_alerts_for_directive(
    *,
    db: AsyncSession,
    directive: Directive,
    case_number: str,
    court_name: str,
    dashboard_case_url: str,
    today: date,
    system_officer_id: str,
    system_officer_name: str,
) -> int:
    case = await db.get(Case, directive.case_id)
    actor = await db.get(User, system_officer_id)
    if case is None or actor is None:
        raise RuntimeError("Reminder delivery requires an existing case and system actor")
    locked = (
        await db.execute(
            select(Directive).where(Directive.id == directive.id).with_for_update()
        )
    ).scalars().first()
    if locked is None:
        return 0
    await _cancel_obsolete(db, locked, locked.deadline, datetime.now(timezone.utc))
    if locked.deadline is None or locked.status not in _REMINDER_STATUSES:
        await db.commit()
        return 0
    days_remaining = (locked.deadline - today).days
    milestone = days_remaining if days_remaining in MILESTONES else None
    recipients: list[tuple[User | None, int, bool]] = []
    if milestone is not None:
        recipients.append((await _owner_recipient(db, locked, case), milestone, False))

    escalation_after = max(0, settings.reminder_escalation_after_days)
    if days_remaining <= -escalation_after:
        recipients.extend(
            (reviewer, -escalation_after, True)
            for reviewer in await _escalation_recipients(db, case)
        )

    sent = 0
    for recipient, target_milestone, escalation in recipients:
        sent += await _deliver_once(
            db=db,
            directive=locked,
            case=case,
            recipient=recipient,
            milestone=target_milestone,
            today=today,
            actor=actor,
            dashboard_case_url=dashboard_case_url,
            escalation=escalation,
        )
    return sent


async def run_reminder_cycle(db: AsyncSession, today: date | None = None) -> int:
    today = today or datetime.now(timezone.utc).date()
    actor = (
        await db.execute(
            select(User).where(User.email == SYSTEM_ACTOR_EMAIL)
        )
    ).scalars().first()
    if actor is None:
        log.error("Reminder cycle skipped: active %s account is missing", SYSTEM_ACTOR_EMAIL)
        return 0

    rows = (
        await db.execute(
            select(Directive, Case)
            .join(Case, Case.id == Directive.case_id)
            .where(
                (Directive.deadline.is_not(None) & Directive.status.in_(_REMINDER_STATUSES))
                | select(ReminderDelivery.id)
                .where(ReminderDelivery.directive_id == Directive.id)
                .exists()
            )
            .order_by(Directive.deadline, Directive.id)
        )
    ).all()
    sent = 0
    for directive, case in rows:
        try:
            sent += await send_deadline_alerts_for_directive(
                db=db,
                directive=directive,
                case_number=case.case_number,
                court_name=case.court_name,
                dashboard_case_url=f"{settings.dashboard_base_url.rstrip('/')}/cases/{case.id}",
                today=today,
                system_officer_id=actor.id,
                system_officer_name=actor.name,
            )
        except Exception:
            await db.rollback()
            log.exception("Reminder cycle failed for directive %s", directive.id)
    return sent
