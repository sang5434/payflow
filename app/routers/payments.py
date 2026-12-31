from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_session
from app.schemas import (
    PG_웹훅_본문,
    결제_생성_요청,
    결제_응답,
    웹훅_처리_응답,
)
from app.services.payment_service import (
    결제_주문_생성,
    웹훅_결제_처리,
    웹훅_서명_검증,
)

router = APIRouter(tags=["결제"])


@router.post(
    "/payments",
    response_model=결제_응답,
    status_code=status.HTTP_201_CREATED,
    summary="크레딧 충전 주문 생성",
)
async def 결제_주문_생성_API(
    요청_본문: 결제_생성_요청,
    멱등키: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    세션: AsyncSession = Depends(get_session),
) -> 결제_응답:
    결제_주문, 재응답_여부 = await 결제_주문_생성(
        세션,
        사용자_아이디=요청_본문.user_id,
        멱등키=멱등키,
        결제_금액=요청_본문.amount_krw,
        크레딧=요청_본문.credits,
    )
    return 결제_응답(
        payment_id=결제_주문.id,
        user_id=결제_주문.user_id,
        idempotency_key=결제_주문.idempotency_key,
        amount_krw=결제_주문.amount_krw,
        credits=결제_주문.credits,
        status=결제_주문.status,
        idempotent_replay=재응답_여부,
        created_at=결제_주문.created_at,
    )


@router.post(
    "/webhooks/pg",
    response_model=웹훅_처리_응답,
    summary="PG 웹훅 수신 (HMAC 검증 + 중복 방어)",
)
async def 웹훅_수신_API(
    요청: Request,
    서명: str = Header(..., alias="X-PG-Signature"),
    세션: AsyncSession = Depends(get_session),
) -> 웹훅_처리_응답:
    원본_본문 = await 요청.body()

    if not 웹훅_서명_검증(원본_본문, 서명, settings.pg_webhook_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="PG 웹훅 HMAC 서명이 유효하지 않습니다.",
        )

    try:
        웹훅_데이터 = PG_웹훅_본문.model_validate_json(원본_본문)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc

    처리_결과 = await 웹훅_결제_처리(
        세션,
        이벤트_아이디=웹훅_데이터.event_id,
        결제_아이디=웹훅_데이터.payment_id,
        목표_상태=웹훅_데이터.status,
    )
    return 웹훅_처리_응답(**처리_결과)
