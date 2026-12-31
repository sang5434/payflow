---
description: PayFlow 프로젝트 네이밍 규칙(내부 한글 · 외부 계약 영어) 및 결제·원장 핵심 불변 규칙
---

# PayFlow 프로젝트 작업 규칙

## 1. 네이밍 규칙 (내부 한글 · 외부 경계 영어)

코드 검증과 도메인 이해 속도를 극대화하기 위해 아래 경계를 일관되게 지킨다.

### 한글로 작성하는 범위 (Python / FastAPI 내부)
- ORM 모델·Pydantic 스키마 **클래스명** (`지갑_모델`, `결제_모델`, `결제_생성_요청`, `원장_대사_응답` 등 — 단, 모델·스키마의 필드명은 DB/JSON 계약과 1:1 일치를 위해 영어 유지)
- 서비스·라우터·워커·헬퍼 **함수명** (`결제_주문_생성`, `웹훅_결제_처리`, `크레딧_예약` 등)
- 함수 내부 **지역 변수명·파라미터명** (`지갑`, `예약권`, `반환_크레딧` 등)
- **테스트 함수명** (`test_실험1_더블클릭_멱등성` 등)
- **FastAPI Swagger 메타정보** (`tags`, `summary`, `description`), docstring, 주석, 에러 메시지(`detail`), 원장 `description`

### 영어로 유지하는 외부 계약 범위
- **파일명·폴더명**: macOS(NFD) ↔ Linux Docker/K8s(NFC) 인코딩 충돌 방지를 위해 영문 `snake_case` 유지
- **URL 경로 및 Path/Query 파라미터명**: `/payments`, `/credits/holds/{hold_id}/capture`
- **HTTP 헤더명**: `Idempotency-Key`, `X-PG-Signature` (ASCII 전용)
- **DB 테이블·컬럼명 & API JSON 키 이름**: `wallets`, `available_credits` (Phase 5 Go 서비스·k6·Prometheus와 공용 계약)
- **Prometheus 메트릭명**: `duplicate_webhook_total`, `dlq_depth` 등 영문 `snake_case` (스펙 강제)

### Go 코드 작성 시 (Phase 5 이후)
- 외부 공개(Export) 및 `encoding/json` 직렬화 대상 함수·타입·구조체 필드는 Go 규칙상 **영문 대문자 시작**으로 작성하고, 설명은 한글 주석으로 남긴다.
- 같은 패키지 내부의 private 헬퍼·지역 변수는 한글 사용 가능.

---

## 2. 결제·원장 도메인 핵심 불변 규칙

- **Append-only 원장**: `ledger_entries`는 절대 `UPDATE`/`DELETE`하지 않고 추가(`INSERT`)만 수행한다.
- **원장 대사 불변식**:
  - `SUM(ledger_entries.available_delta) == wallets.available_credits`
  - `SUM(ledger_entries.held_delta) == wallets.held_credits`
- **데드락 방지 락 순서**: 단일 트랜잭션에서 여러 행을 잠글 때는 항상 `(payments 또는 credit_holds) → wallets` 한 방향으로만 `FOR UPDATE` 락을 획득한다.
- **외부 경계 멱등성**: 결제 생성(`Idempotency-Key`), PG 웹훅(`webhook_events.event_id` UNIQUE + 중복 시 `200 OK`), `HOLD`/`CAPTURE`/`RELEASE` 모두 재시도·중복 요청에 안전해야 한다.

---

## 3. 로컬 실행 환경

- 로컬 환경 변수는 `.env.local`을 사용한다 (`.gitignore` 대상, 템플릿은 `.env.example` 유지).
- M2 16GB 환경에서 동작하도록 모든 컨테이너·K8s 리소스는 경량 구성으로 유지한다.

