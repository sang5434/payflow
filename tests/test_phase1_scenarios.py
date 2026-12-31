import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.db import async_session_factory
from app.models import 원장_기록_모델, 지갑_모델, 크레딧_예약_모델


async def _크레딧_충전_헬퍼(
    클라이언트: httpx.AsyncClient,
    사용자_아이디: str,
    크레딧: int,
    결제_금액: int = 10000,
):
    """테스트 헬퍼: 결제 주문 생성 후 가짜 PG로 즉시 PAID 충전한다."""
    주문_응답 = await 클라이언트.post(
        "/payments",
        headers={"Idempotency-Key": f"idem-topup-{사용자_아이디}-{uuid.uuid4().hex[:6]}"},
        json={"user_id": 사용자_아이디, "amount_krw": 결제_금액, "credits": 크레딧},
    )
    assert 주문_응답.status_code == 201
    결제_아이디 = 주문_응답.json()["payment_id"]

    웹훅_응답 = await 클라이언트.post(
        "/mock-pg/trigger",
        json={"payment_id": 결제_아이디, "status": "PAID", "repeat": 1},
    )
    assert 웹훅_응답.status_code == 200
    assert 웹훅_응답.json()["responses"][0]["body"]["outcome"] == "processed"
    return 결제_아이디


async def test_실험1_더블클릭_멱등성(client: httpx.AsyncClient):
    """실험 1: 같은 Idempotency-Key로 5번 동시 결제 요청(더블클릭) -> 주문 딱 1개만 생성."""
    멱등키 = "idem-double-click-001"
    요청_데이터 = {"user_id": "user_minsu", "amount_krw": 10000, "credits": 1000}

    응답_목록 = await asyncio.gather(
        *[
            client.post("/payments", headers={"Idempotency-Key": 멱등키}, json=요청_데이터)
            for _ in range(5)
        ]
    )

    assert all(응답.status_code == 201 for 응답 in 응답_목록)
    결제_아이디_집합 = {응답.json()["payment_id"] for 응답 in 응답_목록}
    재응답_목록 = [응답.json()["idempotent_replay"] for 응답 in 응답_목록]

    print(
        f"\n[실험 1] 동시 5회 요청 -> 생성된 고유 payment_id 수: "
        f"{len(결제_아이디_집합)} ({결제_아이디_집합})"
    )
    print(
        f"[실험 1] idempotent_replay 분포: "
        f"최초={재응답_목록.count(False)}, 재응답={재응답_목록.count(True)}"
    )

    assert len(결제_아이디_집합) == 1
    assert 재응답_목록.count(False) == 1
    assert 재응답_목록.count(True) == 4

    # 같은 Idempotency-Key에 금액만 바꿔 재요청하면 409 Conflict로 차단
    충돌_응답 = await client.post(
        "/payments",
        headers={"Idempotency-Key": 멱등키},
        json={"user_id": "user_minsu", "amount_krw": 99000, "credits": 9900},
    )
    print(f"[실험 1] 동일 키 다른 금액 재요청 -> HTTP {충돌_응답.status_code}")
    assert 충돌_응답.status_code == 409


async def test_실험2_중복_웹훅_10회_폭주_및_위조서명_차단(client: httpx.AsyncClient):
    """실험 2: 위조 서명 차단 + 동일 PAID 웹훅 10회 동시 폭주 -> 크레딧 딱 1회(1,000)만 지급."""
    주문_응답 = await client.post(
        "/payments",
        headers={"Idempotency-Key": "idem-storm-001"},
        json={"user_id": "user_storm", "amount_krw": 10000, "credits": 1000},
    )
    결제_아이디 = 주문_응답.json()["payment_id"]

    # 1) 위조 HMAC 서명 -> 401 차단
    위조_응답 = await client.post(
        "/mock-pg/trigger",
        json={"payment_id": 결제_아이디, "status": "PAID", "repeat": 1, "corrupt_signature": True},
    )
    assert 위조_응답.json()["responses"][0]["status_code"] == 401

    # 2) 동일 event_id PAID 웹훅 10번 동시 발사
    폭주_응답 = await client.post(
        "/mock-pg/trigger",
        json={
            "payment_id": 결제_아이디,
            "status": "PAID",
            "event_id": "evt_storm_999",
            "repeat": 10,
        },
    )
    결과_목록 = 폭주_응답.json()["responses"]
    처리_결과들 = [결과["body"]["outcome"] for 결과 in 결과_목록]

    print(
        f"\n[실험 2] 동일 웹훅 10회 동시 폭주 -> "
        f"processed={처리_결과들.count('processed')}, "
        f"already_processed={처리_결과들.count('already_processed')}"
    )
    assert all(결과["status_code"] == 200 for 결과 in 결과_목록)
    assert 처리_결과들.count("processed") == 1
    assert 처리_결과들.count("already_processed") == 9

    # 3) 이미 PAID 된 주문에 뒤늦게 다른 event_id로 FAILED 웹훅 도착 -> 상태 역전 차단
    역전_응답 = await client.post(
        "/mock-pg/trigger",
        json={
            "payment_id": 결제_아이디,
            "status": "FAILED",
            "event_id": "evt_late_fail_001",
            "repeat": 1,
        },
    )
    assert 역전_응답.json()["responses"][0]["body"]["outcome"] == "ignored_invalid_transition"
    assert 역전_응답.json()["responses"][0]["body"]["payment_status"] == "PAID"

    # 4) 원장 대사: 10,000이 아니라 정확히 1,000 credits + 오차 0
    대사 = (await client.get("/wallets/user_storm/reconcile")).json()
    print(
        f"[실험 2] 최종 지갑 잔액={대사['wallet_available_credits']}, "
        f"원장합계={대사['ledger_available_sum']}, 오차없음={대사['is_balanced']}"
    )
    assert 대사["wallet_available_credits"] == 1000
    assert 대사["is_balanced"] is True


async def test_실험3_동시성_락_없음_버그재현_vs_FOR_UPDATE_방어(client: httpx.AsyncClient):
    """실험 3: 잔액 500일 때 300 크레딧 HOLD 5개 동시 요청.
    - Part A: FOR UPDATE 없이 구현하면 이중 예약 + Lost Update로 원장이 깨짐을 직접 확인!
    - Part B: 실제 API(FOR UPDATE 락)는 1개만 성공(201), 4개는 402 차단 + 원장 오차 0!
    """
    # ---------- Part A: 락 없는 망가진 구현 재현 ----------
    await _크레딧_충전_헬퍼(client, "user_broken", 크레딧=500, 결제_금액=5000)

    async def 락_없는_위험한_예약(번호: int) -> bool:
        async with async_session_factory() as 세션:
            async with 세션.begin():
                # 의도적 버그: FOR UPDATE 없이 단순 SELECT
                지갑 = (
                    await 세션.execute(select(지갑_모델).where(지갑_모델.user_id == "user_broken"))
                ).scalar_one()
                if 지갑.available_credits < 300:
                    return False

                # 동시 요청들이 모두 available=500을 읽고 들어오도록 50ms 대기
                await asyncio.sleep(0.05)

                예약_아이디 = f"broken_hold_{번호}"
                지갑.available_credits -= 300
                지갑.held_credits += 300
                세션.add(
                    크레딧_예약_모델(
                        id=예약_아이디,
                        user_id="user_broken",
                        idempotency_key=f"idem-broken-{번호}",
                        reserved_credits=300,
                        status="HELD",
                        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                    )
                )
                세션.add(
                    원장_기록_모델(
                        user_id="user_broken",
                        entry_type="HOLD_LOCK",
                        available_delta=-300,
                        held_delta=300,
                        reference_id=예약_아이디,
                        description="락 없는 위험한 HOLD",
                    )
                )
                return True

    버그_결과 = await asyncio.gather(*[락_없는_위험한_예약(i) for i in range(5)])
    버그_대사 = (await client.get("/wallets/user_broken/reconcile")).json()
    print(
        f"\n[실험 3-A 락 없음(버그 재현)] 500 credits 잔액에 300짜리 HOLD 성공 수={버그_결과.count(True)}/5! "
        f"지갑=({버그_대사['wallet_available_credits']}/{버그_대사['wallet_held_credits']}), "
        f"원장합=({버그_대사['ledger_available_sum']}/{버그_대사['ledger_held_sum']}), "
        f"오차=({버그_대사['available_diff']}/{버그_대사['held_diff']})"
    )
    assert 버그_결과.count(True) > 1
    assert 버그_대사["is_balanced"] is False

    # ---------- Part B: 실제 API (SELECT ... FOR UPDATE 락 적용) ----------
    await _크레딧_충전_헬퍼(client, "user_safe", 크레딧=500, 결제_금액=5000)

    안전_응답들 = await asyncio.gather(
        *[
            client.post(
                "/credits/hold",
                headers={"Idempotency-Key": f"idem-safe-hold-{i}"},
                json={"user_id": "user_safe", "credits": 300},
            )
            for i in range(5)
        ]
    )
    상태_코드들 = [응답.status_code for 응답 in 안전_응답들]
    안전_대사 = (await client.get("/wallets/user_safe/reconcile")).json()
    print(
        f"[실험 3-B FOR UPDATE 적용] HTTP 상태 분포={sorted(상태_코드들)} -> "
        f"지갑=({안전_대사['wallet_available_credits']}/{안전_대사['wallet_held_credits']}), "
        f"오차=({안전_대사['available_diff']}/{안전_대사['held_diff']}), 오차없음={안전_대사['is_balanced']}"
    )

    assert 상태_코드들.count(201) == 1
    assert 상태_코드들.count(402) == 4
    assert 안전_대사["wallet_available_credits"] == 200
    assert 안전_대사["wallet_held_credits"] == 300
    assert 안전_대사["is_balanced"] is True


async def test_실험4_예약_확정_반환_및_원장_대사_검산(client: httpx.AsyncClient):
    """실험 4: 충전(1,000) -> 추론1 HOLD(300)->CAPTURE(220, 80반환) -> 추론2 HOLD(300)->RELEASE(300반환) -> 원장 대사."""
    await _크레딧_충전_헬퍼(client, "user_minsu", 크레딧=1000, 결제_금액=10000)

    # 추론 1: 최대 300 예약 -> 실제 220 사용 확정 (80 자동 반환)
    예약1 = (
        await client.post(
            "/credits/hold",
            headers={"Idempotency-Key": "idem-ai-job-1"},
            json={"user_id": "user_minsu", "credits": 300},
        )
    ).json()
    assert 예약1["wallet"]["available_credits"] == 700
    assert 예약1["wallet"]["held_credits"] == 300

    확정1 = (
        await client.post(
            f"/credits/holds/{예약1['hold_id']}/capture",
            json={"actual_credits": 220},
        )
    ).json()
    assert 확정1["status"] == "CAPTURED"
    assert 확정1["captured_credits"] == 220
    assert 확정1["refunded_credits"] == 80
    assert 확정1["wallet"]["available_credits"] == 780
    assert 확정1["wallet"]["held_credits"] == 0

    # 중복 CAPTURE 재요청 -> 멱등 200 OK (잔액 변동 없음)
    확정1_재요청 = (
        await client.post(
            f"/credits/holds/{예약1['hold_id']}/capture",
            json={"actual_credits": 220},
        )
    ).json()
    assert 확정1_재요청["idempotent_replay"] is True
    assert 확정1_재요청["wallet"]["available_credits"] == 780

    # 이미 확정된 HOLD를 RELEASE 시도 -> 409 차단
    잘못된_반환 = await client.post(
        f"/credits/holds/{예약1['hold_id']}/release",
        json={"reason": "late_retry"},
    )
    assert 잘못된_반환.status_code == 409

    # 추론 2: 최대 300 예약 -> GPU 500 실패 -> 전액 RELEASE (780 복구)
    예약2 = (
        await client.post(
            "/credits/hold",
            headers={"Idempotency-Key": "idem-ai-job-2"},
            json={"user_id": "user_minsu", "credits": 300},
        )
    ).json()
    assert 예약2["wallet"]["available_credits"] == 480
    assert 예약2["wallet"]["held_credits"] == 300

    반환2 = (
        await client.post(
            f"/credits/holds/{예약2['hold_id']}/release",
            json={"reason": "gpu_timeout_500"},
        )
    ).json()
    assert 반환2["status"] == "RELEASED"
    assert 반환2["refunded_credits"] == 300
    assert 반환2["wallet"]["available_credits"] == 780
    assert 반환2["wallet"]["held_credits"] == 0

    # 최종 원장 대사 검산
    대사 = (await client.get("/wallets/user_minsu/reconcile")).json()
    print(
        f"\n[실험 4] 최종 잔액={대사['wallet_available_credits']} (기대 780), "
        f"원장 기록 수={대사['ledger_entry_count']}, 오차없음={대사['is_balanced']}"
    )
    assert 대사["wallet_available_credits"] == 780
    assert 대사["wallet_held_credits"] == 0
    assert 대사["ledger_available_sum"] == 780
    assert 대사["ledger_held_sum"] == 0
    assert 대사["is_balanced"] is True
    assert 대사["ledger_entry_count"] == 5
