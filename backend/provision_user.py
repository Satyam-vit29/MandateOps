import asyncio
import getpass
import sys

from sqlalchemy import func, select

from app.database import AsyncSessionLocal
from app.models.user import User
from app.security import hash_password


async def _set_password(email: str, password: str) -> None:
    async with AsyncSessionLocal() as db:
        user = (
            await db.execute(select(User).where(func.lower(User.email) == email.lower()))
        ).scalars().first()
        if user is None:
            raise SystemExit(f"No account exists for {email}")
        if not user.is_active:
            raise SystemExit("Account is inactive; reactivate it through the approved administration process")
        user.password_hash = hash_password(password)
        await db.commit()


def main() -> None:
    email = input("Account email: ").strip()
    password = getpass.getpass("New password (minimum 12 characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if len(password) < 12:
        raise SystemExit("Password must be at least 12 characters")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    asyncio.run(_set_password(email, password))
    print(f"Credentials provisioned for {email}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Password provisioning cancelled")
