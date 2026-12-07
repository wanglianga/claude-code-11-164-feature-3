"""请求体模型。"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    employee_no: str
    password: str


class ClockAdvanceIn(BaseModel):
    minutes: Optional[int] = None
    hours: Optional[float] = None
    days: Optional[float] = None


class ClockSetIn(BaseModel):
    now_min: int = Field(ge=0, le=100_000)


class ShiftCreateIn(BaseModel):
    store_id: Optional[str] = None
    post_id: str
    assignee_id: str
    start_min: int = Field(ge=0, le=100_000)
    end_min: int = Field(ge=0, le=100_000)


class ShiftUpdateIn(BaseModel):
    post_id: Optional[str] = None
    assignee_id: Optional[str] = None
    start_min: Optional[int] = Field(default=None, ge=0, le=100_000)
    end_min: Optional[int] = Field(default=None, ge=0, le=100_000)


class PublishIn(BaseModel):
    shift_ids: list[str] = Field(default_factory=list)
    week_index: Optional[int] = None


class ConfirmIn(BaseModel):
    note: str = ""


class SkillIn(BaseModel):
    employee_id: str
    post_id: str
    valid_from_min: int = Field(ge=0, le=100_000)
    valid_to_min: Optional[int] = Field(default=None, ge=0, le=100_000)
    note: str = ""


class SkillUpdateIn(BaseModel):
    valid_from_min: Optional[int] = Field(default=None, ge=0, le=100_000)
    valid_to_min: Optional[int] = Field(default=None, ge=0, le=100_000)
    note: Optional[str] = None


class SwapCreateIn(BaseModel):
    kind: Literal["delegate", "swap"]
    orig_shift_id: str
    replacement_employee_id: str
    reverse_shift_id: Optional[str] = None
    requester_id: Optional[str] = None


class ConsentIn(BaseModel):
    decision: Literal["consent", "withdraw"]
    note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""
    note: str = ""


class CheckinIn(BaseModel):
    shift_id: str


class DayQuery(BaseModel):
    day: Optional[int] = None


# ============================================================ 跨店借调

class LoanCreateIn(BaseModel):
    employee_id: Optional[str] = None
    orig_shift_id: str
    recv_store_id: str
    recv_post_id: str
    recv_start_min: int = Field(ge=0, le=100_000)
    recv_end_min: int = Field(ge=0, le=100_000)
    access_mode: Literal["local_profile", "token_exchange"] = "local_profile"
    travel_note: str = ""
    employee_confirmed: bool = False
    employee_note: str = ""


class LoanNoteIn(BaseModel):
    note: str = ""
    reason: str = ""


class LoanEmployeeConfirmIn(BaseModel):
    note: str = ""


class HomeApproveIn(BaseModel):
    release_start_min: Optional[int] = Field(default=None, ge=0, le=100_000)
    release_end_min: Optional[int] = Field(default=None, ge=0, le=100_000)
    note: str = ""


class RecvConfirmIn(BaseModel):
    post_id: Optional[str] = None
    recv_start_min: int = Field(ge=0, le=100_000)
    recv_end_min: int = Field(ge=0, le=100_000)
    owner_id: Optional[str] = None
    note: str = ""


class LoanCancelIn(BaseModel):
    reason: str = ""


class LoanTerminateIn(BaseModel):
    reason: str = ""


class SourceLinkIn(BaseModel):
    status: Literal["up", "down"]
    planned_recover_min: Optional[int] = Field(default=None, ge=0, le=100_000)
    note: str = ""


class HomeReturnConfirmIn(BaseModel):
    resume: Literal["auto", "reassigned", "new_shift"] = "auto"
    resume_shift_id: Optional[str] = None
    note: str = ""


class LoanTaskCreateIn(BaseModel):
    code: Optional[str] = None
    store_id: Optional[str] = None
    post_id: str
    title: str = ""
    start_min: int = Field(ge=0, le=100_000)
    end_min: int = Field(ge=0, le=100_000)
    owner_id: Optional[str] = None
    loan_id: Optional[str] = None


class LoanTaskAccessIn(BaseModel):
    loan_id: Optional[str] = None
    mode: Optional[Literal["local_profile", "token_exchange"]] = None
    local_person_id: Optional[str] = None
    access_token: Optional[str] = None


class LoanTaskStopIn(BaseModel):
    reason: str = ""


class LoanScaleIn(BaseModel):
    mode: Literal["local_profile", "token_exchange"] = "local_profile"
