import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Uuid,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class EvidenceSubmission(Base, TimestampMixin):
    __tablename__ = "evidence_submissions"
    __table_args__ = (
        UniqueConstraint("directive_id", "sequence", name="uq_evidence_directive_sequence"),
        CheckConstraint("size_bytes > 0", name="ck_evidence_size_positive"),
        CheckConstraint("length(sha256) = 64", name="ck_evidence_sha256_length"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4()))
    directive_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("directives.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    submitted_by: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    media_type: Mapped[str] = mapped_column(String(64), nullable=False)


class EvidenceDecision(Base, TimestampMixin):
    __tablename__ = "evidence_decisions"
    __table_args__ = (
        UniqueConstraint("submission_id", name="uq_evidence_decision_submission"),
        CheckConstraint(
            "action IN ('approved', 'rejected', 'correction_requested')",
            name="ck_evidence_decision_action",
        ),
        CheckConstraint("length(trim(reason)) >= 3", name="ck_evidence_decision_reason"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4()))
    submission_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("evidence_submissions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reviewer_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DeadlineAmendment(Base, TimestampMixin):
    __tablename__ = "deadline_amendments"
    __table_args__ = (
        CheckConstraint(
            "change_type IN ('source', 'amendment', 'extension', 'stay', 'correction')",
            name="ck_deadline_change_type",
        ),
        CheckConstraint("length(trim(source)) >= 3", name="ck_deadline_source"),
        CheckConstraint("length(trim(basis)) >= 3", name="ck_deadline_basis"),
        CheckConstraint("length(trim(reason)) >= 3", name="ck_deadline_reason"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4()))
    directive_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("directives.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    previous_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    proposed_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    change_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(1000), nullable=False)
    basis: Mapped[str] = mapped_column(String(1000), nullable=False)
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    proposed_by: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    proposed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DeadlineDecision(Base, TimestampMixin):
    __tablename__ = "deadline_decisions"
    __table_args__ = (
        UniqueConstraint("amendment_id", name="uq_deadline_decision_amendment"),
        CheckConstraint("action IN ('approved', 'rejected')", name="ck_deadline_decision_action"),
        CheckConstraint("length(trim(reason)) >= 3", name="ck_deadline_decision_reason"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4()))
    amendment_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("deadline_amendments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reviewer_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
