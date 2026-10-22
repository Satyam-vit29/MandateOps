from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, TokenResponse
from app.security import create_access_token, get_current_user, verify_password


router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    user = (
        await db.execute(select(User).where(func.lower(User.email) == payload.email.lower()))
    ).scalars().first()
    valid_password = verify_password(payload.password, user.password_hash if user else None)
    if user is None or not user.is_active or not valid_password:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = create_access_token(user_id=user.id)
    return TokenResponse(access_token=token, name=user.name, role=user.role.value)


@router.get("/me")
async def me(user: User = Depends(get_current_user)) -> dict:
    return {
        "id": str(user.id),
        "name": user.name,
        "email": user.email,
        "designation": user.designation,
        "department": user.department,
        "role": user.role.value,
    }
