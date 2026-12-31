import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import 원장_기록_모델, 지갑_모델, 크레딧_예약_모델
from app.services.payment_service import 지갑_생성_및_잠금


async def 크레딧_예약(
    세션: AsyncSession,
    *,
    사용자_아이디: str,
    멱등키: str,
    크레딧: int,
    만료_초: int | None = None,
) -> tuple[크레딧_예약_모델, 지갑_모델, bool]:
    """AI 추론 시작 전 최대 예상 크레딧을 예약(HOLD)한다.

    wallets 행에 FOR UPDATE 락을 걸어 동시 요청 시 이중 차감(마이너스 잔액)을 원천 차단한다.
    """
    유효_시간_초 = 만료_초 or settings.default_hold_ttl_seconds

    async with 세션.begin():
        # 1. 지갑 행 락 획득 (동일 유저의 모든 동시 예약 요청을 DB 레벨에서 직렬화)
        지갑 = await 지갑_생성_및_잠금(세션, 사용자_아이디)

        # 2. 락 안에서 멱등키 재확인 (TOCTOU 경쟁 상태 제거)
        기존_예약 = (
            await 세션.execute(
                select(크레딧_예약_모델).where(크레딧_예약_모델.idempotency_key == 멱등키)
            )
        ).scalar_one_or_none()
        if 기존_예약 is not None:
            if 기존_예약.user_id != 사용자_아이디 or 기존_예약.reserved_credits != 크레딧:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="동일한 Idempotency-Key에 서로 다른 크레딧 예약 내용이 전달되었습니다.",
                )
            return 기존_예약, 지갑, True

        # 3. 잔액 검증
        if 지갑.available_credits < 크레딧:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=f"크레딧이 부족합니다: 잔액={지갑.available_credits}, 요청={크레딧}",
            )

        # 4. available -> held 이동 + 예약권 생성 + 원장 기록
        예약_아이디 = f"hold_{uuid.uuid4().hex[:12]}"
        만료_시각 = datetime.now(timezone.utc) + timedelta(seconds=유효_시간_초)

        지갑.available_credits -= 크레딧
        지갑.held_credits += 크레딧

        예약권 = 크레딧_예약_모델(
            id=예약_아이디,
            user_id=사용자_아이디,
            idempotency_key=멱등키,
            reserved_credits=크레딧,
            captured_credits=0,
            refunded_credits=0,
            status="HELD",
            expires_at=만료_시각,
        )
        세션.add(예약권)
        세션.add(
            원장_기록_모델(
                user_id=사용자_아이디,
                entry_type="HOLD_LOCK",
                available_delta=-크레딧,
                held_delta=크레딧,
                reference_id=예약_아이디,
                description=f"AI 추론 크레딧 예약 ({크레딧} credits)",
            )
        )

        return 예약권, 지갑, False


async def 예약_크레딧_확정(
    세션: AsyncSession,
    *,
    예약_아이디: str,
    실사용_크레딧: int,
) -> tuple[크레딧_예약_모델, 지갑_모델, bool]:
    """AI 추론 성공 후 실제 사용량을 확정(CAPTURE)하고 남는 예약 크레딧을 자동 반환한다.

    락 획득 순서: credit_holds (FOR UPDATE) -> wallets (FOR UPDATE)
    """
    async with 세션.begin():
        예약권 = (
            await 세션.execute(
                select(크레딧_예약_모델)
                .where(크레딧_예약_모델.id == 예약_아이디)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if 예약권 is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"크레딧 예약 내역을 찾을 수 없습니다: {예약_아이디}",
            )

        지갑 = await 지갑_생성_및_잠금(세션, 예약권.user_id)

        # 이미 확정(CAPTURED)된 상태면 멱등 재요청인지 검증
        if 예약권.status == "CAPTURED":
            if 예약권.captured_credits == 실사용_크레딧:
                return 예약권, 지갑, True
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"이미 다른 금액({예약권.captured_credits})으로 확정된 예약입니다 "
                    f"(요청={실사용_크레딧})"
                ),
            )

        if 예약권.status != "HELD":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"현재 상태({예약권.status})에서는 확정할 수 없습니다.",
            )

        if 실사용_크레딧 > 예약권.reserved_credits:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"실사용 크레딧({실사용_크레딧})이 예약 크레딧({예약권.reserved_credits})을 "
                    "초과할 수 없습니다."
                ),
            )

        반환_크레딧 = 예약권.reserved_credits - 실사용_크레딧

        지갑.held_credits -= 예약권.reserved_credits
        지갑.available_credits += 반환_크레딧

        예약권.captured_credits = 실사용_크레딧
        예약권.refunded_credits = 반환_크레딧
        예약권.status = "CAPTURED"

        세션.add(
            원장_기록_모델(
                user_id=예약권.user_id,
                entry_type="CAPTURE",
                available_delta=반환_크레딧,
                held_delta=-예약권.reserved_credits,
                reference_id=예약권.id,
                description=(
                    f"AI 추론 확정: 실사용 -{실사용_크레딧} credits / "
                    f"미사용 +{반환_크레딧} credits 반환"
                ),
            )
        )

        return 예약권, 지갑, False


async def 예약_크레딧_반환(
    세션: AsyncSession,
    *,
    예약_아이디: str,
    사유: str = "ai_inference_failed",
) -> tuple[크레딧_예약_모델, 지갑_모델, bool]:
    """AI 추론 실패/취소 시 예약된 크레딧을 전액 반환(RELEASE)한다.

    락 획득 순서: credit_holds (FOR UPDATE) -> wallets (FOR UPDATE)
    """
    async with 세션.begin():
        예약권 = (
            await 세션.execute(
                select(크레딧_예약_모델)
                .where(크레딧_예약_모델.id == 예약_아이디)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if 예약권 is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"크레딧 예약 내역을 찾을 수 없습니다: {예약_아이디}",
            )

        지갑 = await 지갑_생성_및_잠금(세션, 예약권.user_id)

        if 예약권.status == "RELEASED":
            return 예약권, 지갑, True

        if 예약권.status != "HELD":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"현재 상태({예약권.status})에서는 반환할 수 없습니다.",
            )

        반환_크레딧 = 예약권.reserved_credits
        지갑.held_credits -= 반환_크레딧
        지갑.available_credits += 반환_크레딧

        예약권.refunded_credits = 반환_크레딧
        예약권.status = "RELEASED"

        세션.add(
            원장_기록_모델(
                user_id=예약권.user_id,
                entry_type="HOLD_RELEASE",
                available_delta=반환_크레딧,
                held_delta=-반환_크레딧,
                reference_id=예약권.id,
                description=f"예약 크레딧 전액 반환 (+{반환_크레딧} credits / 사유={사유})",
            )
        )

        return 예약권, 지갑, False
