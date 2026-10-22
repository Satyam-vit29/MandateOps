from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.database import get_db
from app.models.directive import Directive
from app.models.user import User, UserRole
from app.schemas.directive import DirectiveStatusUpdateIn
from app.security import require_roles
from app.services.authorization import get_authorized_directive
from app.services.directive_lifecycle import transition_directive


router = APIRouter(prefix="/api/directives", tags=["directives"])


@router.post("/{directive_id}/update-status")
async def update_status(
    directive_id: str,
    payload: DirectiveStatusUpdateIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles(UserRole.OFFICER, UserRole.REVIEWER, UserRole.ADMIN)),
) -> dict:
    await get_authorized_directive(db, directive_id, user)
    directive = (
        await db.execute(
            select(Directive).where(Directive.id == directive_id).with_for_update()
        )
    ).scalars().first()
    if directive is None:
        raise HTTPException(status_code=404, detail="Directive not found")
    await get_authorized_directive(db, directive_id, user)
    await transition_directive(db, directive, user, payload.status, payload.reason)
    try:
        await db.commit()
    except StaleDataError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Directive changed concurrently; reload and retry") from exc
    return {"ok": True, "status": directive.status.value}
