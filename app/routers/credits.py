from fastapi import APIRouter, Depends, Header, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.schemas import (
    예약_반환_요청,
    예약_확정_요청,
    원장_기록_응답,
    원장_대사_응답,
    지갑_요약,
    크레딧_예약_요청,
    크레딧_예약_응답,
)
from app.services.audit_service import 지갑_원장_대사
from app.services.credit_service import (
    예약_크레딧_반환,
    예약_크레딧_확정,
    크레딧_예약,
)

router = APIRouter(tags=["크레딧·원장"])


def _예약_응답_변환(예약권, 지갑, 재응답_여부: bool) -> 크레딧_예약_응답:
    return 크레딧_예약_응답(
        hold_id=예약권.id,
        user_id=예약권.user_id,
        idempotency_key=예약권.idempotency_key,
        reserved_credits=예약권.reserved_credits,
        captured_credits=예약권.captured_credits,
        refunded_credits=예약권.refunded_credits,
        status=예약권.status,
        expires_at=예약권.expires_at,
        idempotent_replay=재응답_여부,
        wallet=지갑_요약(
            user_id=지갑.user_id,
            available_credits=지갑.available_credits,
            held_credits=지갑.held_credits,
            total_credits=지갑.available_credits + 지갑.held_credits,
        ),
    )


@router.post(
    "/credits/hold",
    response_model=크레딧_예약_응답,
    status_code=status.HTTP_201_CREATED,
    summary="AI 추론 전 크레딧 예약 (HOLD)",
)
async def 크레딧_예약_API(
    요청_본문: 크레딧_예약_요청,
    멱등키: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    세션: AsyncSession = Depends(get_session),
) -> 크레딧_예약_응답:
    예약권, 지갑, 재응답_여부 = await 크레딧_예약(
        세션,
        사용자_아이디=요청_본문.user_id,
        멱등키=멱등키,
        크레딧=요청_본문.credits,
        만료_초=요청_본문.ttl_seconds,
    )
    return _예약_응답_변환(예약권, 지갑, 재응답_여부)


@router.post(
    "/credits/holds/{hold_id}/capture",
    response_model=크레딧_예약_응답,
    summary="AI 추론 성공 → 실사용 확정 + 차액 반환 (CAPTURE)",
)
async def 예약_확정_API(
    hold_id: str,
    요청_본문: 예약_확정_요청,
    세션: AsyncSession = Depends(get_session),
) -> 크레딧_예약_응답:
    예약권, 지갑, 재응답_여부 = await 예약_크레딧_확정(
        세션,
        예약_아이디=hold_id,
        실사용_크레딧=요청_본문.actual_credits,
    )
    return _예약_응답_변환(예약권, 지갑, 재응답_여부)


@router.post(
    "/credits/holds/{hold_id}/release",
    response_model=크레딧_예약_응답,
    summary="AI 추론 실패 → 예약 크레딧 전액 반환 (RELEASE)",
)
async def 예약_반환_API(
    hold_id: str,
    요청_본문: 예약_반환_요청,
    세션: AsyncSession = Depends(get_session),
) -> 크레딧_예약_응답:
    예약권, 지갑, 재응답_여부 = await 예약_크레딧_반환(
        세션,
        예약_아이디=hold_id,
        사유=요청_본문.reason,
    )
    return _예약_응답_변환(예약권, 지갑, 재응답_여부)


@router.get(
    "/wallets/{user_id}/reconcile",
    response_model=원장_대사_응답,
    summary="지갑 잔액 vs 원장 합계 대사 검산",
)
async def 지갑_원장_대사_API(
    user_id: str,
    limit: int = 20,
    세션: AsyncSession = Depends(get_session),
) -> 원장_대사_응답:
    대사_결과 = await 지갑_원장_대사(세션, 사용자_아이디=user_id, 조회_건수=limit)
    return 원장_대사_응답(
        user_id=대사_결과["user_id"],
        wallet_available_credits=대사_결과["wallet_available_credits"],
        wallet_held_credits=대사_결과["wallet_held_credits"],
        ledger_available_sum=대사_결과["ledger_available_sum"],
        ledger_held_sum=대사_결과["ledger_held_sum"],
        available_diff=대사_결과["available_diff"],
        held_diff=대사_결과["held_diff"],
        is_balanced=대사_결과["is_balanced"],
        ledger_entry_count=대사_결과["ledger_entry_count"],
        recent_entries=[
            원장_기록_응답(
                id=원장.id,
                entry_type=원장.entry_type,
                available_delta=원장.available_delta,
                held_delta=원장.held_delta,
                reference_id=원장.reference_id,
                description=원장.description,
                created_at=원장.created_at,
            )
            for 원장 in 대사_결과["recent_entries"]
        ],
    )
