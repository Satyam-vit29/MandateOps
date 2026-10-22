import asyncio
import os
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models.audit_log import AuditAction
from app.models.case import Case, CaseStatus
from app.models.directive import Directive, DirectiveStatus, RiskLevel
from app.models.user import User, UserRole
from app.services.audit_service import append_audit_log
from app.security import hash_password

async def run() -> None:
    async with AsyncSessionLocal() as db:
        # system actor
        system = (await db.execute(select(User).where(User.email == "system@aadeshpaalan"))).scalars().first()
        if system is None:
            system = User(
                name="AadeshPaalan System",
                email="system@aadeshpaalan",
                designation="System",
                department="System",
                role=UserRole.ADMIN,
                is_active=False,
            )
            db.add(system)
            await db.flush()
        else:
            system.is_active = False

        # 3 test users
        users = [
            ("Reviewer User", "reviewer@karnataka.gov.in", "Section Officer (Legal)", "Law", UserRole.REVIEWER),
            ("Officer User", "officer@karnataka.gov.in", "Municipal Commissioner", "Urban Development", UserRole.OFFICER),
            ("Admin User", "admin@karnataka.gov.in", "Principal Secretary (Law)", "Law", UserRole.ADMIN),
        ]
        created_users = []
        for name, email, desig, dept, role in users:
            password_key = f"SEED_{role.value.upper()}_PASSWORD"
            initial_password = os.environ.get(password_key)
            u = (await db.execute(select(User).where(User.email == email))).scalars().first()
            if (u is None or not u.password_hash) and (
                not initial_password or len(initial_password) < 12
            ):
                raise RuntimeError(f"Set {password_key} to a value of at least 12 characters to provision {email}")
            if u is None:
                u = User(
                    name=name,
                    email=email,
                    designation=desig,
                    department=dept,
                    role=role,
                    is_active=True,
                    password_hash=hash_password(initial_password),
                )
                db.add(u)
                await db.flush()
            elif not u.password_hash:
                assert initial_password is not None
                u.password_hash = hash_password(initial_password)
            created_users.append(u)

        uploader = created_users[2]  # admin also can upload

        case_specs = [
            ("WP 1234/2025", date(2025, 3, 15), "/app/storage/judgments/sample1.pdf"),
            ("WP 5678/2025", date(2025, 4, 1), "/app/storage/judgments/sample2.pdf"),
        ]
        cases: dict[str, Case] = {}
        new_cases: list[Case] = []
        for case_number, judgment_date, pdf_path in case_specs:
            case = (
                await db.execute(select(Case).where(Case.case_number == case_number))
            ).scalars().first()
            if case is None:
                case = Case(
                    case_number=case_number,
                    court_name="High Court of Karnataka",
                    judgment_date=judgment_date,
                    uploaded_by=uploader.id,
                    department="Law",
                    upload_timestamp=datetime.now(timezone.utc),
                    status=CaseStatus.VERIFIED,
                    pdf_path=pdf_path,
                    raw_text="(seed) sample judgment text",
                    ocr_confidence=0.95,
                )
                db.add(case)
                new_cases.append(case)
            cases[case_number] = case
        await db.flush()

        reviewer = created_users[0]
        directive_specs = [
            (
                "WP 1234/2025",
                "Groundwater compliance report",
                "Para 12",
                0.9,
                "Deputy Secretary, Revenue",
                "Revenue",
                date(2025, 4, 28),
                "Order date + 30 days (seed)",
                RiskLevel.OVERDUE,
            ),
            (
                "WP 1234/2025",
                "Encroachment removal",
                "Para 8",
                0.86,
                "Municipal Commissioner",
                "Urban Development",
                date(2025, 5, 10),
                "Order date + 6 weeks (seed)",
                RiskLevel.DUE_SOON,
            ),
            (
                "WP 5678/2025",
                "SLP monitoring",
                "Para 3",
                0.8,
                "Principal Secretary",
                "Law",
                date(2025, 7, 16),
                "Order date + 90 days (seed)",
                RiskLevel.WATCH,
            ),
        ]
        directives: list[Directive] = []
        for (
            case_number,
            directive_text,
            source_paragraph,
            confidence_score,
            owner_designation,
            owner_department,
            deadline,
            deadline_basis,
            risk_level,
        ) in directive_specs:
            case = cases[case_number]
            exists = await db.scalar(
                select(Directive.id)
                .where(
                    Directive.case_id == case.id,
                    Directive.directive_text == directive_text,
                )
                .limit(1)
            )
            if exists is not None:
                continue
            directives.append(
                Directive(
                    case_id=case.id,
                    directive_text=directive_text,
                    source_paragraph=source_paragraph,
                    confidence_score=confidence_score,
                    owner_designation=owner_designation,
                    owner_department=owner_department,
                    deadline=deadline,
                    deadline_basis=deadline_basis,
                    status=DirectiveStatus.VERIFIED,
                    risk_level=risk_level,
                    requires_human_review=False,
                    verified_by=reviewer.id,
                    verified_at=datetime.now(timezone.utc),
                    notes=None,
                )
            )
        db.add_all(directives)
        await db.flush()

        # Audit logs
        for case in new_cases:
            await append_audit_log(
                db,
                table_name="cases",
                record_id=case.id,
                action=AuditAction.CREATED,
                officer_id=uploader.id,
                officer_name=uploader.name,
                new_value={"event": "seed_case_created"},
            )
        for d in directives:
            await append_audit_log(
                db,
                table_name="directives",
                record_id=d.id,
                action=AuditAction.VERIFIED,
                officer_id=created_users[0].id,
                officer_name=reviewer.name,
                new_value={"event": "seed_directive_verified"},
            )

        await db.commit()


if __name__ == "__main__":
    asyncio.run(run())
