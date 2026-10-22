from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.models.directive import DirectiveStatus
from app.models.user import UserRole
from app.security import hash_password, verify_password
from app.services.directive_lifecycle import transition_directive


def test_password_verification_uses_a_stored_hash() -> None:
    encoded = hash_password("court-compliance-test-password")

    assert encoded.startswith("pbkdf2_sha256$")
    assert verify_password("court-compliance-test-password", encoded)
    assert not verify_password("incorrect-password", encoded)
    assert not verify_password("court-compliance-test-password", None)


@pytest.mark.asyncio
async def test_officer_can_submit_work_for_review_with_a_reason() -> None:
    db = SimpleNamespace(add=Mock(), flush=AsyncMock())
    directive = SimpleNamespace(id="directive-id", status=DirectiveStatus.IN_PROGRESS)
    user = SimpleNamespace(id="officer-id", name="Officer", role=UserRole.OFFICER)

    await transition_directive(
        db,
        directive,
        user,
        DirectiveStatus.SUBMITTED_FOR_REVIEW,
        "Evidence uploaded for review",
        evidence_submission=True,
    )

    assert directive.status is DirectiveStatus.SUBMITTED_FOR_REVIEW
    audit_log = db.add.call_args.args[0]
    assert audit_log.new_value == {
        "status": DirectiveStatus.SUBMITTED_FOR_REVIEW.value,
        "reason": "Evidence uploaded for review",
    }
    db.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_claimed_completion_cannot_be_marked_compliant_without_evidence_approval() -> None:
    db = SimpleNamespace(add=Mock(), flush=AsyncMock())
    directive = SimpleNamespace(id="directive-id", status=DirectiveStatus.SUBMITTED_FOR_REVIEW)
    user = SimpleNamespace(id="reviewer-id", name="Reviewer", role=UserRole.REVIEWER)

    with pytest.raises(HTTPException) as error:
        await transition_directive(
            db,
            directive,
            user,
            DirectiveStatus.COMPLIED,
            "Looks complete",
        )

    assert error.value.status_code == 409
    assert directive.status is DirectiveStatus.SUBMITTED_FOR_REVIEW
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_officer_cannot_submit_for_review_without_persisted_evidence() -> None:
    db = SimpleNamespace(add=Mock(), flush=AsyncMock())
    directive = SimpleNamespace(id="directive-id", status=DirectiveStatus.IN_PROGRESS)
    user = SimpleNamespace(id="officer-id", name="Officer", role=UserRole.OFFICER)

    with pytest.raises(HTTPException) as error:
        await transition_directive(
            db,
            directive,
            user,
            DirectiveStatus.SUBMITTED_FOR_REVIEW,
            "Ready for review",
        )

    assert error.value.status_code == 409
    assert directive.status is DirectiveStatus.IN_PROGRESS
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_pending_directive_cannot_skip_reviewer_verification() -> None:
    db = SimpleNamespace(add=Mock(), flush=AsyncMock())
    directive = SimpleNamespace(id="directive-id", status=DirectiveStatus.PENDING_REVIEW)
    user = SimpleNamespace(id="officer-id", name="Officer", role=UserRole.OFFICER)

    with pytest.raises(HTTPException) as error:
        await transition_directive(
            db,
            directive,
            user,
            DirectiveStatus.IN_PROGRESS,
            "Start execution",
        )

    assert error.value.status_code == 409
    db.add.assert_not_called()
