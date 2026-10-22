from datetime import date, datetime

from typing import Literal

from pydantic import BaseModel, Field

from app.models.directive import DirectiveStatus, RiskLevel


class DirectiveOut(BaseModel):
    id: str
    case_id: str
    directive_text: str
    source_paragraph: str | None = None
    confidence_score: float | None = None
    owner_designation: str
    owner_department: str | None = None
    deadline: date | None = None
    deadline_basis: str | None = None
    status: DirectiveStatus
    risk_level: RiskLevel | None = None
    requires_human_review: bool
    directive_type: str | None = None
    is_enforceable: bool = True
    legal_confidence: float | None = None
    deadline_convention: str | None = None
    verified_by: str | None = None
    verified_at: datetime | None = None
    notes: str | None = None


class DirectiveVerifyIn(BaseModel):
    id: str
    directive_text: str
    source_paragraph: str | None = None
    confidence_score: float | None = None
    owner_designation: str
    owner_department: str | None = None
    deadline: date | None = None
    deadline_basis: str | None = None
    requires_human_review: bool
    directive_type: str | None = None
    is_enforceable: bool = True
    notes: str | None = None


class DirectiveStatusUpdateIn(BaseModel):
    status: DirectiveStatus
    reason: str = Field(min_length=3, max_length=2000)


class EvidenceDecisionIn(BaseModel):
    action: Literal["approved", "rejected", "correction_requested"]
    reason: str = Field(min_length=3, max_length=2000)


class DeadlineAmendmentIn(BaseModel):
    proposed_deadline: date | None
    change_type: Literal["amendment", "extension", "stay", "correction"]
    source: str = Field(min_length=3, max_length=1000)
    basis: str = Field(min_length=3, max_length=1000)
    reason: str = Field(min_length=3, max_length=2000)


class DeadlineDecisionIn(BaseModel):
    action: Literal["approved", "rejected"]
    reason: str = Field(min_length=3, max_length=2000)
