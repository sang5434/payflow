from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class 지갑_모델(Base):
    """유저별 현재 잔액(가용 크레딧 + 추론 예약 중 크레딧)."""

    __tablename__ = "wallets"
    __table_args__ = (
        CheckConstraint("available_credits >= 0", name="ck_wallets_available_non_negative"),
        CheckConstraint("held_credits >= 0", name="ck_wallets_held_non_negative"),
    )

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    available_credits: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    held_credits: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class 결제_모델(Base):
    """PG 크레딧 충전 주문 테이블 (상태 머신: PENDING -> PAID / FAILED)."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount_krw > 0", name="ck_payments_amount_positive"),
        CheckConstraint("credits > 0", name="ck_payments_credits_positive"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    amount_krw: Mapped[int] = mapped_column(BigInteger, nullable=False)
    credits: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class 웹훅_이벤트_모델(Base):
    """PG가 보낸 웹훅 event_id를 저장해 중복 수신(at-least-once)을 DB 레벨에서 차단."""

    __tablename__ = "webhook_events"

    event_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    payment_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("payments.id"), index=True, nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class 크레딧_예약_모델(Base):
    """AI 추론 시작 전 최대 예상 크레딧을 임시 격리(HOLD)하는 예약 테이블."""

    __tablename__ = "credit_holds"
    __table_args__ = (
        CheckConstraint("reserved_credits > 0", name="ck_holds_reserved_positive"),
        CheckConstraint("captured_credits >= 0", name="ck_holds_captured_non_negative"),
        CheckConstraint("refunded_credits >= 0", name="ck_holds_refunded_non_negative"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    reserved_credits: Mapped[int] = mapped_column(BigInteger, nullable=False)
    captured_credits: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    refunded_credits: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="HELD")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class 원장_기록_모델(Base):
    """절대 UPDATE/DELETE 하지 않는 Append-only 원장 테이블.

    불변 검산식:
      SUM(available_delta) == wallets.available_credits
      SUM(held_delta)      == wallets.held_credits
    """

    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False)
    available_delta: Mapped[int] = mapped_column(BigInteger, nullable=False)
    held_delta: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reference_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
