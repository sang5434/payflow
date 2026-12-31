import hashlib
import hmac
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import 결제_모델, 원장_기록_모델, 웹훅_이벤트_모델, 지갑_모델


def 웹훅_서명_생성(원본_본문: bytes, 시크릿: str) -> str:
    """PG 웹훅 본문에 대한 HMAC-SHA256 서명 문자열을 생성한다."""
    return hmac.new(시크릿.encode("utf-8"), 원본_본문, hashlib.sha256).hexdigest()


def 웹훅_서명_검증(원본_본문: bytes, 서명: str, 시크릿: str) -> bool:
    """타이밍 공격을 막는 상수 시간 비교(compare_digest)로 HMAC 서명을 검증한다."""
    기대_서명 = 웹훅_서명_생성(원본_본문, 시크릿)
    return hmac.compare_digest(기대_서명, 서명)


async def 지갑_생성_및_잠금(세션: AsyncSession, 사용자_아이디: str) -> 지갑_모델:
    """유저 지갑 행이 없으면 경쟁 상태 없이 생성한 뒤 FOR UPDATE로 행 락을 획득한다."""
    생성_쿼리 = (
        pg_insert(지갑_모델)
        .values(user_id=사용자_아이디, available_credits=0, held_credits=0)
        .on_conflict_do_nothing(index_elements=["user_id"])
    )
    await 세션.execute(생성_쿼리)

    조회_결과 = await 세션.execute(
        select(지갑_모델).where(지갑_모델.user_id == 사용자_아이디).with_for_update()
    )
    return 조회_결과.scalar_one()


async def 결제_주문_생성(
    세션: AsyncSession,
    *,
    사용자_아이디: str,
    멱등키: str,
    결제_금액: int,
    크레딧: int,
) -> tuple[결제_모델, bool]:
    """Idempotency-Key 기반 크레딧 충전 주문 생성.

    동시에 같은 멱등키가 여러 번 들어와도 DB UNIQUE 제약(ON CONFLICT DO NOTHING)으로
    딱 1건의 주문만 생성된다.
    """
    신규_결제_아이디 = f"pay_{uuid.uuid4().hex[:12]}"

    async with 세션.begin():
        삽입_쿼리 = (
            pg_insert(결제_모델)
            .values(
                id=신규_결제_아이디,
                user_id=사용자_아이디,
                idempotency_key=멱등키,
                amount_krw=결제_금액,
                credits=크레딧,
                status="PENDING",
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(결제_모델.id)
        )
        삽입된_아이디 = (await 세션.execute(삽입_쿼리)).scalar_one_or_none()

        조회_결과 = await 세션.execute(
            select(결제_모델).where(결제_모델.idempotency_key == 멱등키)
        )
        결제_주문 = 조회_결과.scalar_one()

        if 삽입된_아이디 is None:
            # 기존 멱등키를 재사용했는데 주문 내용이 다르면 409 충돌로 차단
            if (
                결제_주문.user_id != 사용자_아이디
                or 결제_주문.amount_krw != 결제_금액
                or 결제_주문.credits != 크레딧
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="동일한 Idempotency-Key에 서로 다른 결제 요청 내용이 전달되었습니다.",
                )
            return 결제_주문, True

        return 결제_주문, False


async def 웹훅_결제_처리(
    세션: AsyncSession,
    *,
    이벤트_아이디: str,
    결제_아이디: str,
    목표_상태: str,
) -> dict:
    """PG 웹훅 처리 (단일 DB 트랜잭션).

    락 획득 순서: payments (FOR UPDATE) -> wallets (FOR UPDATE)
    (모든 서비스에서 wallets를 마지막에 잠가 데드락을 원천 방지한다.)
    """
    async with 세션.begin():
        # 1. 결제 주문 행 잠금
        결제_조회 = await 세션.execute(
            select(결제_모델).where(결제_모델.id == 결제_아이디).with_for_update()
        )
        결제_주문 = 결제_조회.scalar_one_or_none()
        if 결제_주문 is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"결제 주문을 찾을 수 없습니다: {결제_아이디}",
            )

        # 2. event_id 유니크 삽입으로 중복 웹훅(at-least-once) 차단
        이벤트_삽입_쿼리 = (
            pg_insert(웹훅_이벤트_모델)
            .values(
                event_id=이벤트_아이디,
                payment_id=결제_아이디,
                event_type=목표_상태,
            )
            .on_conflict_do_nothing(index_elements=["event_id"])
            .returning(웹훅_이벤트_모델.event_id)
        )
        삽입된_이벤트 = (await 세션.execute(이벤트_삽입_쿼리)).scalar_one_or_none()
        if 삽입된_이벤트 is None:
            기존_지갑 = (
                await 세션.execute(
                    select(지갑_모델).where(지갑_모델.user_id == 결제_주문.user_id)
                )
            ).scalar_one_or_none()
            return {
                "event_id": 이벤트_아이디,
                "payment_id": 결제_주문.id,
                "payment_status": 결제_주문.status,
                "outcome": "already_processed",
                "duplicate": True,
                "wallet_available_credits": (
                    기존_지갑.available_credits if 기존_지갑 else 0
                ),
            }

        # 3. 상태 머신 전이 검증 (PENDING -> PAID / FAILED 만 허용)
        if 결제_주문.status != "PENDING":
            기존_지갑 = (
                await 세션.execute(
                    select(지갑_모델).where(지갑_모델.user_id == 결제_주문.user_id)
                )
            ).scalar_one_or_none()
            return {
                "event_id": 이벤트_아이디,
                "payment_id": 결제_주문.id,
                "payment_status": 결제_주문.status,
                "outcome": "ignored_invalid_transition",
                "duplicate": False,
                "wallet_available_credits": (
                    기존_지갑.available_credits if 기존_지갑 else 0
                ),
            }

        # 4. 상태 갱신 + PAID인 경우 지갑 충전 + Append-only 원장 기록을 한 트랜잭션으로 커밋
        결제_주문.status = 목표_상태
        지갑_가용_크레딧 = None

        if 목표_상태 == "PAID":
            지갑 = await 지갑_생성_및_잠금(세션, 결제_주문.user_id)
            지갑.available_credits += 결제_주문.credits
            지갑_가용_크레딧 = 지갑.available_credits

            세션.add(
                원장_기록_모델(
                    user_id=결제_주문.user_id,
                    entry_type="TOPUP",
                    available_delta=결제_주문.credits,
                    held_delta=0,
                    reference_id=결제_주문.id,
                    description=f"PG 충전 완료 ({결제_주문.amount_krw:,}원 / event={이벤트_아이디})",
                )
            )

        return {
            "event_id": 이벤트_아이디,
            "payment_id": 결제_주문.id,
            "payment_status": 결제_주문.status,
            "outcome": "processed",
            "duplicate": False,
            "wallet_available_credits": 지갑_가용_크레딧,
        }
