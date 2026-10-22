from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import fitz
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.api.routes import cases as case_routes
from app.api.routes import compliance as compliance_routes
from app.models import Base
from app.models.case import Case, CaseStatus
from app.models.directive import Directive, DirectiveStatus, RiskLevel
from app.models.operations import ReminderDelivery
from app.models.user import User, UserRole
from app.services import processing_pipeline
from app.services.accountability_report import (
    build_accountability_report,
    report_csv,
    report_pdf,
)
from app.services.alert_service import _dedupe_key, _escalation_recipients
from app.services import alert_service
from app.services.authorization import get_authorized_case, get_authorized_directive
from app.services.rules_engine import compute_deadline
from app.config import settings


def _make_schema():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine


def _insert_case(engine) -> tuple[str, str, str]:
    user_id = str(uuid.uuid4())
    case_id = str(uuid.uuid4())
    directive_id = str(uuid.uuid4())
    with Session(engine) as session:
        session.add(
            User(
                id=user_id,
                name="Reviewer",
                email="reviewer@example.test",
                password_hash="hash",
                designation="Reviewer",
                department="Revenue",
                role=UserRole.REVIEWER,
                is_active=True,
            )
        )
        session.add(
            Case(
                id=case_id,
                case_number="WP 1/2025",
                court_name="High Court of Karnataka",
                uploaded_by=user_id,
                department="Revenue",
                upload_timestamp=datetime.now(timezone.utc),
                status=CaseStatus.PENDING_REVIEW,
                pdf_path="/tmp/judgment.pdf",
                pdf_sha256="a" * 64,
            )
        )
        session.add(
            Directive(
                id=directive_id,
                case_id=case_id,
                directive_text="Issue the order within thirty days",
                owner_designation="Deputy Commissioner",
                owner_department="Revenue",
                deadline=date(2025, 6, 1),
                deadline_basis="within thirty days",
                status=DirectiveStatus.PENDING_REVIEW,
                risk_level=RiskLevel.OVERDUE,
                requires_human_review=True,
                version=1,
            )
        )
        session.commit()
    return user_id, case_id, directive_id


def _result(values):
    class Result:
        def scalars(self):
            return self

        def first(self):
            return values[0] if values else None

        def one(self):
            return values[0]

    return Result()


@pytest.mark.asyncio
async def test_reviewer_case_and_directive_access_is_department_scoped() -> None:
    case = SimpleNamespace(
        id="case-id",
        uploaded_by="uploader-id",
        department="Revenue",
    )
    directive = SimpleNamespace(
        id="directive-id",
        case_id="case-id",
        owner_department="Revenue",
    )
    reviewer = SimpleNamespace(
        id="reviewer-id",
        role=UserRole.REVIEWER,
        department="Transport",
    )
    db = SimpleNamespace(get=AsyncMock(side_effect=[case, directive, case]), scalar=AsyncMock(return_value=None))

    with pytest.raises(HTTPException) as case_error:
        await get_authorized_case(db, case.id, reviewer)
    assert case_error.value.status_code == 404

    with pytest.raises(HTTPException) as directive_error:
        await get_authorized_directive(db, directive.id, reviewer)
    assert directive_error.value.status_code == 404


@pytest.mark.asyncio
async def test_case_pdf_route_requires_authorization_and_stays_in_storage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_path = tmp_path / "judgment.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 test")
    monkeypatch.setattr(settings, "storage_path", str(tmp_path))
    case = SimpleNamespace(
        id="case-id",
        uploaded_by="uploader-id",
        department="Revenue",
        pdf_path=str(pdf_path),
    )
    db = SimpleNamespace(get=AsyncMock(return_value=case), scalar=AsyncMock(return_value=None))
    uploader = SimpleNamespace(id="other-uploader", role=UserRole.UPLOADER, department="Revenue")

    with pytest.raises(HTTPException) as unauthorized:
        await case_routes.serve_pdf("case-id", db, uploader)
    assert unauthorized.value.status_code == 404

    authorized = SimpleNamespace(id="uploader-id", role=UserRole.UPLOADER, department="Revenue")
    response = await case_routes.serve_pdf("case-id", db, authorized)
    assert response.path == pdf_path.resolve()
    assert response.media_type == "application/pdf"


@pytest.mark.asyncio
async def test_evidence_pdf_checks_server_stored_hash_and_authorization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    evidence_path = evidence_dir / "submission.pdf"
    contents = b"%PDF-1.4 evidence"
    evidence_path.write_bytes(contents)
    submission = SimpleNamespace(
        id="evidence-id",
        directive_id="directive-id",
        file_path=str(evidence_path),
        sha256=hashlib.sha256(contents).hexdigest(),
        sequence=1,
    )
    directive = SimpleNamespace(id="directive-id")
    user = SimpleNamespace(id="admin-id", role=UserRole.ADMIN, name="Admin")
    monkeypatch.setattr(settings, "storage_path", str(tmp_path))
    monkeypatch.setattr(
        compliance_routes,
        "get_authorized_directive",
        AsyncMock(return_value=directive),
    )
    db = SimpleNamespace(get=AsyncMock(return_value=submission))

    response = await compliance_routes.evidence_pdf("evidence-id", db, user)
    assert response.path == evidence_path.resolve()

    submission.sha256 = "0" * 64
    with pytest.raises(HTTPException) as tampered:
        await compliance_routes.evidence_pdf("evidence-id", db, user)
    assert tampered.value.status_code == 409


@pytest.mark.asyncio
async def test_evidence_approval_decision_moves_only_submitted_directive_to_complied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submission = SimpleNamespace(
        id="evidence-id",
        directive_id="directive-id",
        sha256="a" * 64,
    )
    directive = SimpleNamespace(
        id="directive-id",
        status=DirectiveStatus.SUBMITTED_FOR_REVIEW,
    )
    reviewer = SimpleNamespace(
        id="reviewer-id",
        name="Reviewer",
        role=UserRole.REVIEWER,
        department="Revenue",
    )
    db = SimpleNamespace(
        execute=AsyncMock(side_effect=[_result([submission]), _result([directive])]),
        scalar=AsyncMock(return_value=None),
        add=Mock(),
        flush=AsyncMock(),
        commit=AsyncMock(),
    )
    monkeypatch.setattr(
        compliance_routes,
        "get_authorized_directive",
        AsyncMock(return_value=directive),
    )
    payload = SimpleNamespace(action="approved", reason="Evidence confirms compliance")

    result = await compliance_routes.decide_evidence("evidence-id", payload, db, reviewer)

    assert result["directive_status"] == DirectiveStatus.COMPLIED.value
    assert directive.status is DirectiveStatus.COMPLIED
    assert any(isinstance(call.args[0], compliance_routes.EvidenceDecision) for call in db.add.call_args_list)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_extraction_failure_is_persisted_without_overwriting_prior_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = SimpleNamespace(id="case-id")
    run = SimpleNamespace(
        id="run-id",
        case_id="case-id",
        run_number=2,
        status="queued",
        reprocess_only=True,
        result_data={"directives": [{"directive_text": "Original result"}]},
        error_message=None,
        started_at=None,
        completed_at=None,
    )
    db = SimpleNamespace(
        get=AsyncMock(side_effect=[case, run, run]),
        execute=AsyncMock(return_value=_result([run])),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    monkeypatch.setattr(
        processing_pipeline,
        "_process_case_body",
        AsyncMock(side_effect=RuntimeError("provider secret details")),
    )

    with pytest.raises(RuntimeError):
        await processing_pipeline.process_case_async(db, case.id, run_id=run.id)

    assert run.status == "failed"
    assert run.result_data == {"directives": [{"directive_text": "Original result"}]}
    assert run.error_message == "RuntimeError: Extraction failed; consult backend logs"
    assert "provider secret" not in run.error_message


@pytest.mark.asyncio
async def test_extraction_success_records_versioned_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = SimpleNamespace(id="case-id")
    run = SimpleNamespace(
        id="run-id",
        case_id="case-id",
        run_number=2,
        status="queued",
        reprocess_only=True,
        result_data=None,
        error_message=None,
        started_at=None,
        completed_at=None,
    )
    db = SimpleNamespace(
        get=AsyncMock(side_effect=[case, run, run]),
        execute=AsyncMock(return_value=_result([run])),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    result_data = {"metadata": {"case_number": "WP 1/2025"}, "directives": []}
    monkeypatch.setattr(
        processing_pipeline,
        "_process_case_body",
        AsyncMock(return_value=result_data),
    )

    await processing_pipeline.process_case_async(db, case.id, run_id=run.id)

    assert run.status == "succeeded"
    assert run.result_data == result_data
    assert run.completed_at is not None


def test_orm_concurrent_update_and_reminder_dedup_constraints() -> None:
    engine = _make_schema()
    _, case_id, directive_id = _insert_case(engine)
    try:
        with Session(engine) as first, Session(engine) as second:
            first_directive = first.get(Directive, directive_id)
            second_directive = second.get(Directive, directive_id)
            first_directive.notes = "First update"
            first.commit()
            second_directive.notes = "Stale update"
            with pytest.raises(StaleDataError):
                second.commit()
            second.rollback()

        with Session(engine) as session:
            now = datetime.now(timezone.utc)
            session.add(
                ReminderDelivery(
                    directive_id=directive_id,
                    dedupe_key="stable-dedupe",
                    milestone_days_before=7,
                    deadline_snapshot=date(2025, 6, 1),
                    recipient="officer@example.test",
                    recipient_role="officer",
                    attempt_number=1,
                    status="sent",
                    attempted_at=now,
                    delivered_at=now,
                )
            )
            session.flush()
            session.add(
                ReminderDelivery(
                    directive_id=directive_id,
                    dedupe_key="stable-dedupe",
                    milestone_days_before=7,
                    deadline_snapshot=date(2025, 6, 1),
                    recipient="officer@example.test",
                    recipient_role="officer",
                    attempt_number=1,
                    status="sent",
                    attempted_at=now,
                    delivered_at=now,
                )
            )
            with pytest.raises(IntegrityError):
                session.flush()
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_department_report_counts_and_exports_as_of_and_case_links() -> None:
    now = datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc)
    pending_case = SimpleNamespace(
        id="case-1",
        department="Revenue",
        upload_timestamp=datetime(2025, 6, 1, 10, 0, tzinfo=timezone.utc),
    )
    case = SimpleNamespace(
        id="case-1",
        case_number="WP 1/2025",
        court_name="High Court",
        department="Revenue",
    )
    directive = SimpleNamespace(
        id="directive-1",
        case_id=case.id,
        owner_department="Revenue",
        directive_text="Issue an order",
        deadline=date(2025, 5, 31),
        risk_level=RiskLevel.OVERDUE,
        status=DirectiveStatus.IN_PROGRESS,
    )

    class ReportDB:
        def __init__(self):
            self.results = [
                SimpleNamespace(all=lambda: [(directive, case, 2)]),
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [pending_case])),
            ]

        async def execute(self, _query):
            return self.results.pop(0)

    admin = SimpleNamespace(id="admin", role=UserRole.ADMIN, department="All")
    report = await build_accountability_report(ReportDB(), admin, as_of=now)

    assert report["as_of"] == now.isoformat()
    assert report["departments"] == [
        {
            "department": "Revenue",
            "overdue_count": 1,
            "upcoming_count": 0,
            "unresolved_evidence_count": 2,
            "verification_waiting_hours": 2.0,
        }
    ]
    assert report["items"][0]["case_url"] == "/cases/case-1"
    csv_content = report_csv(report).decode("utf-8-sig")
    assert now.isoformat() in csv_content
    assert "/cases/case-1" in csv_content
    pdf = fitz.open(stream=report_pdf(report), filetype="pdf")
    assert "Department Accountability Report" in pdf[0].get_text()
    assert any(link.get("uri", "").endswith("/cases/case-1") for link in pdf[0].get_links())


@pytest.mark.asyncio
async def test_department_report_queries_are_scoped_to_reviewer_department() -> None:
    captured = []

    class ScopedDB:
        async def execute(self, query):
            compiled = query.compile(dialect=postgresql.dialect())
            captured.append((str(compiled), tuple(str(value) for value in compiled.params.values())))
            return SimpleNamespace(
                all=lambda: [],
                scalars=lambda: SimpleNamespace(all=lambda: []),
            )

    reviewer = SimpleNamespace(
        id="reviewer-id",
        role=UserRole.REVIEWER,
        department="Revenue",
    )
    await build_accountability_report(ScopedDB(), reviewer)
    assert len(captured) == 2
    assert all("lower(cases.department)" in sql for sql, _ in captured)
    assert all("revenue" in params for _, params in captured)


@pytest.mark.asyncio
async def test_escalation_query_excludes_unauthorized_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "reminder_escalation_roles", "reviewer,admin,officer")
    reviewer = SimpleNamespace(role=UserRole.REVIEWER, department="Revenue")
    admin = SimpleNamespace(role=UserRole.ADMIN, department="Other")
    case = SimpleNamespace(department="Revenue")
    captured = {}

    class EscalationDB:
        async def execute(self, query):
            compiled = query.compile(dialect=postgresql.dialect())
            captured["sql"] = str(compiled)
            captured["params"] = tuple(str(value) for value in compiled.params.values())
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: [reviewer, admin])
            )

    recipients = await _escalation_recipients(EscalationDB(), case)
    assert recipients == [reviewer, admin]
    assert "users.department" in captured["sql"]
    role_parameter = captured["params"][0]
    assert "REVIEWER" in role_parameter
    assert "ADMIN" in role_parameter
    assert "OFFICER" not in role_parameter


def test_extraction_accept_payload_cannot_supply_candidate_value() -> None:
    payload = case_routes.ExtractionFieldAcceptRequest.model_validate(
        {
            "directive_id": "directive-id",
            "candidate_index": 0,
            "field_name": "directive_text",
            "reason": "Reviewer accepted new text",
            "value": "untrusted client override",
        }
    )
    assert not hasattr(payload, "value")


def test_reminder_dedupe_key_changes_for_deadline_or_recipient() -> None:
    directive = SimpleNamespace(id="directive-id")
    current = _dedupe_key(directive, date(2025, 6, 1), 7, "officer@example.test")
    assert current == _dedupe_key(directive, date(2025, 6, 1), 7, "officer@example.test")
    assert current != _dedupe_key(directive, date(2025, 6, 2), 7, "officer@example.test")
    assert current != _dedupe_key(directive, date(2025, 6, 1), 7, "reviewer@example.test")


@pytest.mark.asyncio
async def test_reminder_failure_is_persisted_and_retry_is_backed_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directive = SimpleNamespace(
        id="directive-id",
        case_id="case-id",
        deadline=date(2025, 6, 1),
        directive_text="Issue an order",
        owner_designation="Officer",
        risk_level=RiskLevel.OVERDUE,
        status=DirectiveStatus.IN_PROGRESS,
    )
    case = SimpleNamespace(
        id="case-id",
        case_number="WP 1/2025",
        court_name="High Court",
        department="Revenue",
    )
    recipient = SimpleNamespace(
        id="officer-id",
        email="officer@example.test",
        name="Officer",
        designation="Officer",
        role=UserRole.OFFICER,
        department="Revenue",
        is_active=True,
    )
    actor = SimpleNamespace(id="system-id", name="System")
    result = SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: []),
    )
    db = SimpleNamespace(
        execute=AsyncMock(return_value=result),
        add=Mock(),
        flush=AsyncMock(),
        commit=AsyncMock(),
        refresh=AsyncMock(),
        get=AsyncMock(return_value=recipient),
    )

    def fail_send(_message):
        raise RuntimeError("mail relay unavailable")

    monkeypatch.setattr(alert_service, "_send_email", fail_send)
    sent = await alert_service._deliver_once(
        db=db,
        directive=directive,
        case=case,
        recipient=recipient,
        milestone=0,
        today=date(2025, 6, 1),
        actor=actor,
        dashboard_case_url="http://localhost/cases/case-id",
    )

    delivery = db.add.call_args_list[0].args[0]
    assert sent is False
    assert delivery.status == "failed"
    assert "mail relay unavailable" in delivery.failure_reason
    assert delivery.attempt_number == 1

    prior_result = SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: [delivery]),
    )
    db.execute = AsyncMock(return_value=prior_result)
    add_calls_before = db.add.call_count
    retry_sent = await alert_service._deliver_once(
        db=db,
        directive=directive,
        case=case,
        recipient=recipient,
        milestone=0,
        today=date(2025, 6, 1),
        actor=actor,
        dashboard_case_url="http://localhost/cases/case-id",
    )
    assert retry_sent is False
    assert db.add.call_count == add_calls_before


def test_holiday_deadline_edge_case_still_rolls_forward() -> None:
    deadline = compute_deadline(
        "within 2 days",
        date(2025, 5, 2),
        court="High Court of Karnataka",
    )
    assert deadline.deadline == date(2025, 5, 5)
