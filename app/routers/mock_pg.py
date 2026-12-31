import asyncio
import json
import uuid

import httpx
from fastapi import APIRouter, Request

from app.config import settings
from app.schemas import 가짜_PG_발사_요청, 가짜_PG_발사_응답
from app.services.payment_service import 웹훅_서명_생성

router = APIRouter(prefix="/mock-pg", tags=["가짜 PG 시뮬레이터"])


@router.post(
    "/trigger",
    response_model=가짜_PG_발사_응답,
    summary="가짜 PG 웹훅 발사 (중복 폭주·위조 서명 실험)",
)
async def 가짜_PG_웹훅_발사_API(
    요청_본문: 가짜_PG_발사_요청,
    요청: Request,
) -> 가짜_PG_발사_응답:
    """로컬 실험용 가짜 PG 발사기.

    repeat > 1 로 설정하면 동일한 event_id 웹훅을 동시에 여러 번 쏴서
    실제 PG의 중복 전달(at-least-once) 폭주 상황을 재현한다.
    """
    이벤트_아이디 = 요청_본문.event_id or f"evt_{uuid.uuid4().hex[:12]}"
    원본_본문 = json.dumps(
        {
            "event_id": 이벤트_아이디,
            "payment_id": 요청_본문.payment_id,
            "status": 요청_본문.status,
        }
    ).encode("utf-8")

    서명 = (
        "corrupted-signature"
        if 요청_본문.corrupt_signature
        else 웹훅_서명_생성(원본_본문, settings.pg_webhook_secret)
    )

    전송_어댑터 = httpx.ASGITransport(app=요청.app)
    async with httpx.AsyncClient(transport=전송_어댑터, base_url="http://mock-pg") as 클라이언트:
        요청_목록 = [
            클라이언트.post(
                "/webhooks/pg",
                content=원본_본문,
                headers={
                    "Content-Type": "application/json",
                    "X-PG-Signature": 서명,
                },
            )
            for _ in range(요청_본문.repeat)
        ]
        응답_목록 = await asyncio.gather(*요청_목록)

    결과_목록 = []
    for 시도_번호, 응답 in enumerate(응답_목록, start=1):
        try:
            본문_데이터 = 응답.json()
        except Exception:
            본문_데이터 = {"text": 응답.text}
        결과_목록.append(
            {
                "attempt": 시도_번호,
                "status_code": 응답.status_code,
                "body": 본문_데이터,
            }
        )

    return 가짜_PG_발사_응답(
        event_id=이벤트_아이디,
        payment_id=요청_본문.payment_id,
        repeat=요청_본문.repeat,
        responses=결과_목록,
    )
