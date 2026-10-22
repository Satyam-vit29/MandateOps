from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.case import Case
from app.models.directive import Directive
from app.models.user import User, UserRole


async def get_authorized_case(db: AsyncSession, case_id: str, user: User) -> Case:
    case = await db.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    if user.role == UserRole.ADMIN:
        return case

    allowed = False
    if user.role == UserRole.UPLOADER:
        allowed = case.uploaded_by == user.id
    elif user.role == UserRole.REVIEWER:
        allowed = case.department.casefold() == user.department.casefold()
    elif user.role == UserRole.OFFICER:
        allowed = bool(
            await db.scalar(
                select(Directive.id).where(
                    Directive.case_id == case.id,
                    Directive.owner_department.is_not(None),
                    func.lower(Directive.owner_department) == user.department.lower(),
                ).limit(1)
            )
        )
    if not allowed:
        raise HTTPException(status_code=404, detail="Case not found")
    return case


async def get_authorized_directive(db: AsyncSession, directive_id: str, user: User) -> Directive:
    directive = await db.get(Directive, directive_id)
    if directive is None:
        raise HTTPException(status_code=404, detail="Directive not found")
    case = await db.get(Case, directive.case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Directive not found")

    if user.role == UserRole.ADMIN:
        return directive
    allowed = (
        user.role == UserRole.UPLOADER and case.uploaded_by == user.id
    ) or (
        user.role == UserRole.REVIEWER and case.department.casefold() == user.department.casefold()
    ) or (
        user.role == UserRole.OFFICER
        and directive.owner_department is not None
        and directive.owner_department.casefold() == user.department.casefold()
    )
    if not allowed:
        raise HTTPException(status_code=404, detail="Directive not found")
    return directive
