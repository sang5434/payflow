from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import 원장_기록_모델, 지갑_모델


async def 지갑_원장_대사(
    세션: AsyncSession,
    사용자_아이디: str,
    조회_건수: int = 20,
) -> dict:
    """지갑 현재 잔액과 Append-only 원장 합계를 대사(Reconciliation)한다."""
    지갑 = (
        await 세션.execute(select(지갑_모델).where(지갑_모델.user_id == 사용자_아이디))
    ).scalar_one_or_none()
    지갑_가용 = 지갑.available_credits if 지갑 else 0
    지갑_예약 = 지갑.held_credits if 지갑 else 0

    집계_결과 = await 세션.execute(
        select(
            func.coalesce(func.sum(원장_기록_모델.available_delta), 0),
            func.coalesce(func.sum(원장_기록_모델.held_delta), 0),
            func.count(원장_기록_모델.id),
        ).where(원장_기록_모델.user_id == 사용자_아이디)
    )
    원장_가용_합계, 원장_예약_합계, 원장_건수 = 집계_결과.one()

    최근_원장_목록 = list(
        (
            await 세션.execute(
                select(원장_기록_모델)
                .where(원장_기록_모델.user_id == 사용자_아이디)
                .order_by(원장_기록_모델.id.desc())
                .limit(조회_건수)
            )
        )
        .scalars()
        .all()
    )

    가용_오차 = 지갑_가용 - int(원장_가용_합계)
    예약_오차 = 지갑_예약 - int(원장_예약_합계)

    return {
        "user_id": 사용자_아이디,
        "wallet_available_credits": 지갑_가용,
        "wallet_held_credits": 지갑_예약,
        "ledger_available_sum": int(원장_가용_합계),
        "ledger_held_sum": int(원장_예약_합계),
        "available_diff": 가용_오차,
        "held_diff": 예약_오차,
        "is_balanced": 가용_오차 == 0 and 예약_오차 == 0,
        "ledger_entry_count": int(원장_건수),
        "recent_entries": 최근_원장_목록,
    }
