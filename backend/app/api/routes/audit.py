import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.case import Case
from app.models.directive import Directive
from app.models.user import User
from app.security import get_current_user
from app.services.authorization import get_authorized_case, get_authorized_directive


router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/{record_id}")
async def audit_trail(
    record_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    try:
        normalized_id = str(uuid.UUID(record_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Audit record not found") from exc
    case = await db.get(Case, normalized_id)
    if case is not None:
        await get_authorized_case(db, case.id, user)
    else:
        directive = await db.get(Directive, normalized_id)
        if directive is None:
            raise HTTPException(status_code=404, detail="Audit record not found")
        await get_authorized_directive(db, directive.id, user)

    logs = (
        await db.execute(
            select(AuditLog)
            .where(AuditLog.record_id == normalized_id)
            .order_by(AuditLog.timestamp.desc())
            .limit(2000)
        )
    ).scalars().all()
    return {
        "record_id": str(record_id),
        "items": [
            {
                "id": str(l.id),
                "table_name": l.table_name,
                "record_id": str(l.record_id),
                "action": l.action.value,
                "officer_id": str(l.officer_id),
                "officer_name": l.officer_name,
                "timestamp": l.timestamp.isoformat(),
                "old_value": l.old_value,
                "new_value": l.new_value,
                "ip_address": l.ip_address,
            }
            for l in logs
        ],
    }
