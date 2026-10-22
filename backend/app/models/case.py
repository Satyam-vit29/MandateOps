import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class CaseStatus(str, enum.Enum):
    PROCESSING = "processing"
    PENDING_REVIEW = "pending_review"
    VERIFIED = "verified"
    ACTIVE = "active"
    CLOSED = "closed"


class Case(Base, TimestampMixin):
    __tablename__ = "cases"
    __table_args__ = (
        CheckConstraint(
            "pdf_sha256 IS NULL OR length(pdf_sha256) = 64",
            name="ck_cases_pdf_sha256_length",
        ),
        Index(
            "uq_cases_department_pdf_sha256",
            text("lower(department)"),
            "pdf_sha256",
            unique=True,
        ),
    )

    id = Column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4()))
    case_number: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    court_name: Mapped[str] = mapped_column(String(255), nullable=False)
    judgment_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    uploaded_by: Mapped[str] = mapped_column(Uuid(as_uuid=False), ForeignKey("users.id"), nullable=False)
    department: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    upload_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[CaseStatus] = mapped_column(
        Enum(CaseStatus, name="case_status", values_callable=lambda enum_type: [item.value for item in enum_type]),
        nullable=False,
    )
    pdf_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    pdf_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))

    directives: Mapped[list["Directive"]] = relationship(back_populates="case", cascade="all, delete-orphan")
    __mapper_args__ = {"version_id_col": version}


from app.models.directive import Directive  # noqa: E402
