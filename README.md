# PayFlow — AI SaaS 크레딧 결제·원장 & 분산/K8s 실험실

AI 프로덕트 스타트업의 실전 과금 흐름(**PG 크레딧 충전 → AI 추론 `HOLD / CAPTURE / RELEASE` → 원장 대사 → 비동기 워커/DLQ → Kubernetes 무중단/카오스**)을 단계적으로 구현하고 검증하는 개인 R&D 프로젝트입니다.

## 로드맵
- **Phase 1 (현재)**: FastAPI + PostgreSQL 코어 (멱등성 결제, 상태 머신, HMAC 웹훅 중복 방어, `HOLD/CAPTURE/RELEASE`, `FOR UPDATE` 동시성 제어, Append-only 원장 대사)
- **Phase 2**: Transactional Outbox + Redis Streams + Async Worker (지수 백오프, DLQ, 만료 HOLD 자동 회수)
- **Phase 3**: 로컬 Kubernetes (`kind`) 배포, HPA, 무중단 롤링 업데이트 & `kubectl rollout undo`
- **Phase 4**: Prometheus/Grafana 관측성 & k6 부하/카오스(Pod Kill) 테스트
- **Phase 5**: 병목 컴포넌트 Go 포팅 및 전후 벤치마크 비교

## Phase 1 빠른 실행

```bash
# 1. PostgreSQL 시작
docker compose up -d

# 2. 가상환경 및 의존성 설치
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. 4가지 "깨뜨려보기" 실험 테스트 실행
pytest -v -s

# 4. API 서버 실행 (Swagger: http://localhost:8000/docs)
uvicorn app.main:app --reload
```

## Phase 1 핵심 불변식 (원장 대사)
모든 잔액 변동은 수정·삭제가 불가능한 `ledger_entries`에 기록되며, 언제든 `/wallets/{user_id}/reconcile`로 아래 식의 오차가 `0`임을 검증합니다.

- `SUM(ledger_entries.available_delta) == wallets.available_credits`
- `SUM(ledger_entries.held_delta) == wallets.held_credits`

