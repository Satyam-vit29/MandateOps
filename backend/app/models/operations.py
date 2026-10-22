import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ExtractionRun(Base, TimestampMixin):
    __tablename__ = "extraction_runs"
    __table_args__ = (
        UniqueConstraint("case_id", "run_number", name="uq_extraction_case_run_number"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="ck_extraction_run_status",
        ),
        CheckConstraint("run_number > 0", name="ck_extraction_run_number_positive"),
        Index("ix_extraction_runs_case_created", "case_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    case_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("cases.id", ondelete="RESTRICT"), nullable=False
    )
    run_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    reprocess_only: Mapped[bool] = mapped_column(nullable=False, default=False, server_default=text("false"))
    triggered_by: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    source_pdf_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExtractionFieldDecision(Base, TimestampMixin):
    __tablename__ = "extraction_field_decisions"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "directive_id", "field_name", name="uq_extraction_field_decision"
        ),
        CheckConstraint(
            "field_name IN ('directive_text', 'source_paragraph', 'confidence_score', "
            "'owner_designation', 'owner_department', 'deadline', 'deadline_basis', "
            "'requires_human_review', 'directive_type', 'is_enforceable', "
            "'legal_confidence', 'deadline_convention', 'notes')",
            name="ck_extraction_field_name",
        ),
        CheckConstraint("length(trim(reason)) >= 3", name="ck_extraction_field_reason"),
    )

    id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    run_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("extraction_runs.id", ondelete="RESTRICT"), nullable=False
    )
    directive_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("directives.id", ondelete="RESTRICT"), nullable=False
    )
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)
    old_value: Mapped[object | None] = mapped_column(JSON, nullable=True)
    accepted_value: Mapped[object | None] = mapped_column(JSON, nullable=True)
    accepted_by: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ReminderDelivery(Base, TimestampMixin):
    __tablename__ = "reminder_deliveries"
    __table_args__ = (
        UniqueConstraint("dedupe_key", "attempt_number", name="uq_reminder_delivery_attempt"),
        CheckConstraint(
            "status IN ('sending', 'sent', 'failed', 'cancelled')",
            name="ck_reminder_delivery_status",
        ),
        CheckConstraint("attempt_number > 0", name="ck_reminder_attempt_positive"),
        Index("ix_reminder_deliveries_directive", "directive_id"),
    )

    id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    directive_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("directives.id", ondelete="RESTRICT"), nullable=False
    )
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    milestone_days_before: Mapped[int] = mapped_column(Integer, nullable=False)
    deadline_snapshot: Mapped[date | None] = mapped_column(nullable=True)
    recipient: Mapped[str | None] = mapped_column(String(320), nullable=True)
    recipient_role: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
