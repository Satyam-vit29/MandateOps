from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_log import AuditAction
from app.models.directive import Directive, DirectiveStatus
from app.models.user import User, UserRole
from app.services.audit_service import append_audit_log


async def transition_directive(
    db: AsyncSession,
    directive: Directive,
    user: User,
    target: DirectiveStatus,
    reason: str,
    *,
    evidence_approved: bool = False,
    evidence_decision: bool = False,
    evidence_submission: bool = False,
) -> None:
    if len(reason.strip()) < 3:
        raise HTTPException(status_code=422, detail="A transition reason of at least 3 characters is required")

    transitions: dict[tuple[DirectiveStatus, DirectiveStatus], set[UserRole]] = {
        (DirectiveStatus.VERIFIED, DirectiveStatus.IN_PROGRESS): {UserRole.OFFICER, UserRole.ADMIN},
        (DirectiveStatus.IN_PROGRESS, DirectiveStatus.SUBMITTED_FOR_REVIEW): {
            UserRole.OFFICER,
            UserRole.ADMIN,
        },
        (DirectiveStatus.REJECTED, DirectiveStatus.IN_PROGRESS): {UserRole.OFFICER, UserRole.ADMIN},
        (DirectiveStatus.SUBMITTED_FOR_REVIEW, DirectiveStatus.REJECTED): {
            UserRole.REVIEWER,
            UserRole.ADMIN,
        },
        (DirectiveStatus.SUBMITTED_FOR_REVIEW, DirectiveStatus.IN_PROGRESS): {
            UserRole.REVIEWER,
            UserRole.ADMIN,
        },
        (DirectiveStatus.SUBMITTED_FOR_REVIEW, DirectiveStatus.COMPLIED): {
            UserRole.REVIEWER,
            UserRole.ADMIN,
        },
        (DirectiveStatus.COMPLIED, DirectiveStatus.IN_PROGRESS): {UserRole.REVIEWER, UserRole.ADMIN},
        (DirectiveStatus.DISPUTED, DirectiveStatus.IN_PROGRESS): {UserRole.REVIEWER, UserRole.ADMIN},
        (DirectiveStatus.VERIFIED, DirectiveStatus.DISPUTED): {UserRole.OFFICER, UserRole.ADMIN},
        (DirectiveStatus.IN_PROGRESS, DirectiveStatus.DISPUTED): {UserRole.OFFICER, UserRole.ADMIN},
    }
    permitted_roles = transitions.get((directive.status, target))
    if permitted_roles is None or user.role not in permitted_roles:
        raise HTTPException(
            status_code=409,
            detail=f"Transition {directive.status.value} -> {target.value} is not permitted for this role",
        )
    if target == DirectiveStatus.COMPLIED and not evidence_approved:
        raise HTTPException(status_code=409, detail="Compliance requires an approved evidence submission")
    if target == DirectiveStatus.SUBMITTED_FOR_REVIEW and not evidence_submission:
        raise HTTPException(status_code=409, detail="Submission for review requires a stored evidence PDF")
    if directive.status == DirectiveStatus.SUBMITTED_FOR_REVIEW and not evidence_decision:
        raise HTTPException(status_code=409, detail="A submitted directive must be resolved through its evidence review")

    old_status = directive.status
    directive.status = target
    await append_audit_log(
        db,
        table_name="directives",
        record_id=directive.id,
        action=AuditAction.STATUS_CHANGED,
        officer_id=user.id,
        officer_name=user.name,
        timestamp=datetime.now(timezone.utc),
        old_value={"status": old_status.value},
        new_value={"status": target.value, "reason": reason.strip()},
    )
