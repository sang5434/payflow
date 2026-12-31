from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


# ---------- 결제 ----------
class 결제_생성_요청(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64, examples=["user_minsu"])
    amount_krw: int = Field(..., gt=0, examples=[10000])
    credits: int = Field(..., gt=0, examples=[1000])


class 결제_응답(BaseModel):
    payment_id: str
    user_id: str
    idempotency_key: str
    amount_krw: int
    credits: int
    status: str
    idempotent_replay: bool = False
    created_at: datetime


class PG_웹훅_본문(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=128, examples=["evt_999"])
    payment_id: str = Field(..., min_length=1, max_length=64)
    status: Literal["PAID", "FAILED"]


class 웹훅_처리_응답(BaseModel):
    event_id: str
    payment_id: str
    payment_status: str
    outcome: Literal["processed", "already_processed", "ignored_invalid_transition"]
    duplicate: bool = False
    wallet_available_credits: int | None = None


# ---------- 가짜 PG 시뮬레이터 ----------
class 가짜_PG_발사_요청(BaseModel):
    payment_id: str
    status: Literal["PAID", "FAILED"] = "PAID"
    event_id: str | None = None
    repeat: int = Field(default=1, ge=1, le=50, description="동일 웹훅 중복 발사 횟수")
    corrupt_signature: bool = Field(default=False, description="일부러 위조된 HMAC 서명 전송")


class 가짜_PG_발사_응답(BaseModel):
    event_id: str
    payment_id: str
    repeat: int
    responses: list[dict]


# ---------- 크레딧 (HOLD / CAPTURE / RELEASE) ----------
class 크레딧_예약_요청(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64, examples=["user_minsu"])
    credits: int = Field(..., gt=0, examples=[300])
    ttl_seconds: int | None = Field(default=None, ge=10, le=3600)


class 예약_확정_요청(BaseModel):
    actual_credits: int = Field(..., ge=0, examples=[220])


class 예약_반환_요청(BaseModel):
    reason: str = Field(default="ai_inference_failed", max_length=200)


class 지갑_요약(BaseModel):
    user_id: str
    available_credits: int
    held_credits: int
    total_credits: int


class 크레딧_예약_응답(BaseModel):
    hold_id: str
    user_id: str
    idempotency_key: str
    reserved_credits: int
    captured_credits: int
    refunded_credits: int
    status: str
    expires_at: datetime
    idempotent_replay: bool = False
    wallet: 지갑_요약


# ---------- 원장 대사 (Reconciliation) ----------
class 원장_기록_응답(BaseModel):
    id: int
    entry_type: str
    available_delta: int
    held_delta: int
    reference_id: str
    description: str
    created_at: datetime


class 원장_대사_응답(BaseModel):
    user_id: str
    wallet_available_credits: int
    wallet_held_credits: int
    ledger_available_sum: int
    ledger_held_sum: int
    available_diff: int
    held_diff: int
    is_balanced: bool
    ledger_entry_count: int
    recent_entries: list[원장_기록_응답]
