# 배송 상태 자동 갱신 구현 계획서

> 이 계획서는 코드 조사(`src/shipments/` 아래 파일 21개), 판매자 설문, trackhub 문서(2026-09판)를 바탕으로 작성했다.
> 다른 팀원이나 에이전트가 이 문서만 보고 구현할 수 있도록 결정 사항과 그 근거를 함께 적었다.

## 0. 용어

| 용어 | 뜻 |
|---|---|
| 송장 | tracking number (운송장 번호) |
| 집화 | pickup (택배사가 물건을 가져가는 것) |
| 폴링 | 일정한 간격으로 서버에 상태를 물어보는 방식 |
| 서킷 브레이커 | 실패가 이어질 때 호출을 잠시 끊어 장애가 번지는 것을 막는 패턴 |
| trackhub | 이번에 사용하는 택배 조회 중계 서비스 |

---

## 1. 배경과 목표

### 1.1 요구사항이 정해진 과정
- 사용자와 요구사항을 두 번 주고받았다. 처음 요청은 **'배송 조회 링크 추가'**였고, 논의 끝에 **배송 상태 자동 갱신**으로 범위를 넓혔다.

### 1.2 현재 상황
- 지금은 판매자가 배송 상태를 손으로 바꾼다. 최근 한 달 동안 **수동 변경이 94,000건** 있었다.
- 판매자 설문(응답 212명)에서 **68%가 자동 갱신을 원했다.**
- `ShipmentService`는 388줄이고 메서드가 14개다. 배송 모듈의 테스트 커버리지는 지금 58%다.

### 1.3 목표
- 배송 중인 주문의 상태를 trackhub로 45분마다 자동 조회해 `shipments`와 주문 상태를 갱신한다.
- 배송 이벤트 이력을 남겨 CS 문의에 답할 수 있게 한다.
- 구매자에게 `out_for_delivery`, `delivered` 시점에 알림톡을 보낸다.
- 판매자가 수동으로 새로고침할 수 있게 한다.

---

## 2. 범위

### 2.1 1차 범위 (이번 작업)
- 국내 택배사 세 곳: `cj`, `hanjin`, `lotte`
- 택배사별 사용 비율: cj 52%, hanjin 21%, lotte 18%, 기타 9%. 즉 1차 범위로 전체 배송의 91%를 덮는다.

### 2.2 제외 (2차로 미룸)
- **해외 배송**: 중계 서비스가 해외 택배사 12곳 중 4곳만 지원해서 뺐다.
- **퀵 배송**: 2차로 미룬다.

### 2.3 나중에 생각할 것 (이번 범위 아님)
- 배송 지연 예측
- 판매자용 배송 지연 일일 요약 메일

---

## 3. 방식 결정과 근거

### 3.1 검토한 대안

| 대안 | 내용 | 결과 | 제외 이유 |
|---|---|---|---|
| 대안 1 | 택배사 세 곳의 API를 직접 연동 | 제외 | 계약이 세 건 필요하고 인증 방식이 제각각이다 |
| 대안 2 | 택배사가 상태를 알려 주는 웹훅 방식 | 제외 | hanjin이 웹훅을 지원하지 않는다 |
| 대안 3 | 구매자가 조회할 때만 실시간으로 불러오기 | 제외 | 주문 상태를 자동으로 바꿀 수 없다 |
| **채택** | 택배 조회 중계 서비스 `trackhub`의 API를 폴링 | 채택 | 계약 1건, 인증 1종, 상태 자동 변경 가능 |

### 3.2 중계 서비스 선택
- `trackhub`, `parcelio`, `shipwatch` 세 곳을 비교했다. **가격과 국내 택배사 지원 수**를 보고 `trackhub`를 골랐다.
- trackhub 계약 담당자와 한 번 통화했고 요금표 PDF를 받았다.
- 요금제: 월 고정 요금제(무제한)도 검토했지만 조회량이 적어 **종량제**를 골랐다.

### 3.3 폴링 주기: 45분
- 15분, 45분, 90분을 비교했다.
  - 15분: 월 약 507만 원이 든다.
  - 90분: '배송 출발' 알림이 평균 45분 늦어진다.
  - **45분으로 정했다.** 월 약 169만 원.

### 3.4 비용 계산

> ⚠️ **경고**: trackhub는 호출 한 번에 22원을 받는다. 45분 주기면 **월 약 169만 원**이 든다.
> **예산 승인이 나기 전에는 운영에서 켜지 않는다. 승인은 팀 리드가 한다.**

| 항목 | 값 |
|---|---|
| 배송 중 주문 평균 | 8,000건 |
| 묶음 크기 | 100건 |
| 한 바퀴 호출 수 | 80회 |
| 하루 실행 횟수 (45분 주기) | 32번 |
| 하루 호출 수 | 2,560회 |
| 호출당 요금 | 22원 |
| 하루 비용 | 56,320원 |
| 월 비용 (30일 기준) | 약 169만 원 |

참고: 같은 계산을 15분 주기(하루 96번)로 하면 하루 168,960원, 월 약 507만 원이다.

---

## 4. 전체 구조

```
[BullMQ 반복 작업: shipment-tracking, 45분]
        │
        ▼
[워커 (동시 실행 4)] ── 배송 중 shipments를 100건씩 묶음
        │
        ▼  POST /v1/trackings/batch  (송장 번호 + 택배사 코드만 전송)
     [trackhub]
        │
        ▼
[응답 처리]
  ├─ shipment_events 저장 (유니크 제약으로 중복 무시)
  ├─ shipments.tracking_status / last_tracked_at / delivered_at 갱신
  ├─ OrderStatusService.transition() → delivered + 10일 자동 구매 확정 타이머
  ├─ 알림톡 delivery-status (out_for_delivery, delivered 일 때만)
  └─ 21일 지난 건은 tracking_expired 로 표시 후 조회 중단
```

---

## 5. 데이터 모델

### 5.1 새 테이블 `shipment_events`

| 컬럼 | 설명 |
|---|---|
| `id` | PK |
| `shipment_id` | `shipments` FK |
| `status` | trackhub 상태 원문 (예: `IN_TRANSIT`) |
| `location` | 이벤트 위치 (예: `옥천HUB`) |
| `description` | 이벤트 설명 (예: `간선 상차`) |
| `occurred_at` | 이벤트 발생 시각 (타임존 포함) |
| `carrier_payload` | trackhub 원본 이벤트(JSON) |

- 유니크 제약: `(shipment_id, status, occurred_at)` — 같은 이벤트가 두 번 들어오지 않게 한다. 폴링마다 같은 이벤트 목록이 다시 오므로 반드시 필요하다.
- 보관 기간: **90일**. 근거: CS 문의의 97%가 배송 완료 후 60일 안에 온다.

### 5.2 `shipments` 테이블에 컬럼 3개 추가

| 컬럼 | 설명 |
|---|---|
| `tracking_status` | 내부 배송 상태 (`shipping`, `out_for_delivery`, `delivered`, `delivery_issue`, `tracking_expired` 등) |
| `last_tracked_at` | 마지막으로 trackhub에서 조회한 시각 |
| `delivered_at` | 배송 완료 시각 |

### 5.3 택배사 코드
- 택배사 코드는 `carriers` 테이블의 `trackhub_code` 컬럼에 둔다.

### 5.4 마이그레이션
- 파일: `migrations/20261215_add_shipment_tracking.ts`

```ts
// migrations/20261215_add_shipment_tracking.ts (스케치)
export async function up(db) {
  await db.schema.createTable('shipment_events', (t) => {
    t.bigIncrements('id');
    t.bigInteger('shipment_id').notNullable().references('shipments.id');
    t.string('status').notNullable();
    t.string('location');
    t.string('description');
    t.timestamp('occurred_at', { useTz: true }).notNullable();
    t.jsonb('carrier_payload');
    t.unique(['shipment_id', 'status', 'occurred_at']);
  });
  await db.schema.alterTable('shipments', (t) => {
    t.string('tracking_status');
    t.timestamp('last_tracked_at', { useTz: true });
    t.timestamp('delivered_at', { useTz: true });
  });
  await db.schema.alterTable('carriers', (t) => {
    t.string('trackhub_code');
  });
}

export async function down(db) {
  await db.schema.alterTable('carriers', (t) => t.dropColumn('trackhub_code'));
  await db.schema.alterTable('shipments', (t) => {
    t.dropColumn('tracking_status');
    t.dropColumn('last_tracked_at');
    t.dropColumn('delivered_at');
  });
  await db.schema.dropTable('shipment_events');
}
```

### 5.5 초안에서 바뀐 점 (왜 이렇게 정했나)
- 초안에서는 **주문 테이블**에 배송 상태 컬럼을 넣으려 했다. 한 주문에 송장이 여러 개일 수 있어 `shipments`로 옮겼다.
- 초안에서는 **이력 없이 최신 상태만** 저장하려 했다. CS 문의에 답하려면 이력이 필요해서 `shipment_events`를 만들기로 바꿨다.

---

## 6. trackhub 연동

### 6.1 API
- 엔드포인트: `POST /v1/trackings/batch`
- 묶음 크기: 100건 (trackhub가 허용하는 최대값)
- 호출 한도: 분당 300회. 넘으면 `429`가 오고, **지수 백오프**로 다시 시도한다.
- 참고 문서: trackhub 문서 2026-09판

요청 예시:
```json
{"items": [{"carrier": "cj", "trackingNumber": "6012345678901"}]}
```

응답 예시:
```json
{"trackingNumber": "6012345678901", "status": "IN_TRANSIT", "events": [{"occurredAt": "2026-12-02T09:14:00+09:00", "location": "옥천HUB", "description": "간선 상차"}]}
```

### 6.2 상태 매핑
trackhub 상태는 아홉 가지다: `ACCEPTED`, `PICKED_UP`, `IN_TRANSIT`, `AT_HUB`, `OUT_FOR_DELIVERY`, `DELIVERED`, `EXCEPTION`, `RETURNED`, `UNKNOWN`.

| trackhub | 내부 상태 |
|---|---|
| `IN_TRANSIT` | `shipping` |
| `OUT_FOR_DELIVERY` | `out_for_delivery` |
| `DELIVERED` | `delivered` |
| `EXCEPTION` | `delivery_issue` |
| `ACCEPTED`, `PICKED_UP`(집화), `AT_HUB`, `RETURNED`, `UNKNOWN` | **매핑 없음 → 내부 상태를 바꾸지 않는다** |

매핑이 없는 상태라도 이벤트 자체는 `shipment_events`에 저장한다(이력은 CS 대응용).

```ts
// src/shipments/tracking/status-mapper.ts (스케치)
const STATUS_MAP: Record<string, string> = {
  IN_TRANSIT: 'shipping',
  OUT_FOR_DELIVERY: 'out_for_delivery',
  DELIVERED: 'delivered',
  EXCEPTION: 'delivery_issue',
};
export function mapTrackhubStatus(status: string): string | null {
  return STATUS_MAP[status] ?? null; // null이면 내부 상태 유지
}
```

### 6.3 개인정보
- trackhub에는 **송장 번호와 택배사 코드만** 보낸다. 수령인 이름과 주소는 보내지 않는다.

### 6.4 인증과 시크릿
- API 키는 환경 변수 `TRACKHUB_API_KEY`로 읽는다.
- 시크릿 매니저의 `shopdesk/prod/trackhub`에 저장한다.
- 등록 명령:
  ```bash
  aws secretsmanager create-secret --name shopdesk/prod/trackhub
  ```

### 6.5 샌드박스 시험 결과
- trackhub 샌드박스에서 송장 30개로 시험했다. 3개는 `UNKNOWN`으로 나왔다 → 매핑 없음 처리(상태 유지)가 실제로 필요하다.
- 응답 시간: 한 건 평균 420ms, 100건 묶음은 1.9초.

### 6.6 알려진 위험
> ⚠️ **경고**: `lotte`는 trackhub에서 상태가 최대 6시간 늦게 바뀐다는 말이 있다. **직접 확인하지는 못했다.** lotte를 켠 뒤 `tracking_lag_seconds`와 CS 문의로 확인한다.

---

## 7. 스케줄과 워커

- BullMQ 반복 작업으로 돌린다. 큐 이름: `shipment-tracking`
- 주기: 45분 (`TRACKING_POLL_INTERVAL_MINUTES=45`)
- 워커 동시 실행 수: **4**. 분당 300회 한도 안에서 계산한 값이다.
  - 참고: 100건 묶음 응답이 1.9초이므로 워커 4개가 쉬지 않고 돌아도 분당 약 126회로, 재시도를 감안해도 한도 300회 안에 들어간다.
- 조회 대상: 배송 중이고, 발송 후 21일이 지나지 않은 `shipments`
- 조회 중단 조건:
  - 배송 완료(`delivered`)가 되면 멈춘다.
  - 조회 기한(발송 후 **21일**)이 지나면 멈추고 `tracking_expired`로 표시한다.
  - 21일 근거: 국내 배송의 99.8%가 12일 안에 끝난다.
- 인프라: 12월 2일 인프라팀과 큐 용량을 논의했다. Redis 메모리 여유는 3.1GB다.
- 등록 명령:
  ```bash
  npm run job:register -- shipment-tracking
  ```

```ts
// src/shipments/tracking/tracking.processor.ts (스케치)
async function runTrackingCycle() {
  if (!flags.SHIPMENT_TRACKING_ENABLED) return;
  if (circuitBreaker.isOpen()) return;

  await expireOldShipments(env.TRACKING_MAX_AGE_DAYS); // 21일 → tracking_expired
  const targets = await shipmentRepo.findTrackable(); // 배송 중 + 활성 택배사
  for (const chunk of chunkBy(targets, env.TRACKING_BATCH_SIZE)) { // 100
    await queue.add('track-batch', { shipmentIds: chunk.map((s) => s.id) });
  }
}

async function trackBatch(shipments) {
  const res = await trackhub.batch(
    shipments.map((s) => ({ carrier: s.carrier.trackhubCode, trackingNumber: s.trackingNumber })),
  ); // 429 → 지수 백오프 재시도
  for (const r of res) await trackingService.apply(r);
  metrics.tracking_poll_total.inc();
}
```

### 7.1 결과 반영 (`TrackingService.apply`)
1. 응답의 `events`를 `shipment_events`에 insert (유니크 충돌은 무시).
2. `status`를 매핑. 매핑이 없으면 `last_tracked_at`만 갱신하고 끝.
3. 매핑된 상태가 기존 `tracking_status`와 다르면 갱신.
4. `out_for_delivery`, `delivered`로 바뀌면 알림톡 `delivery-status` 발송.
5. `delivered`이면 `delivered_at` 저장, `OrderStatusService.transition()`으로 주문을 `delivered`로 바꾸고 10일 뒤 자동 구매 확정 타이머를 건다.

---

## 8. 주문 상태와 자동 구매 확정

- 배송이 끝나면 주문 상태를 `delivered`로 바꾸고, **10일 뒤 자동 구매 확정**이 되도록 타이머를 건다.
- 10일은 현행 이용약관 8조의 값이다.

> ❓ **미해결 질문**: 자동 구매 확정의 기준을 **배송 완료**로 할지 **구매자의 수령 확인**으로 할지 정해지지 않았다.
> 운영 정책 담당 **서지안 님이 2026-12-10까지** 답한다.
> 구현은 타이머 시작 시점을 한 곳(`OrderStatusService`)에 모아 두어 답에 따라 바꾸기 쉽게 한다.

---

## 9. 송장 번호 검사

- 송장 번호를 등록할 때 택배사별 형식으로 검사한다. 틀리면 `422`와 `INVALID_TRACKING_NUMBER`를 돌려준다.
- 지원하지 않는 택배사면 `422`와 `CARRIER_NOT_SUPPORTED`.
- 형식 (각 택배사 고객센터 안내 페이지에서 확인):

| 택배사 | 형식 | 정규식 |
|---|---|---|
| `cj` | 숫자 10~12자리 | `^\d{10,12}$` |
| `hanjin` | 숫자 10~12자리 | `^\d{10,12}$` |
| `lotte` | 숫자 12자리 | `^\d{12}$` |

```ts
// ShipmentService.register() 안에 추가 (스케치)
const FORMATS = { cj: /^\d{10,12}$/, hanjin: /^\d{10,12}$/, lotte: /^\d{12}$/ };
const re = FORMATS[carrier];
if (!re) throw new HttpError(422, 'CARRIER_NOT_SUPPORTED');
if (!re.test(trackingNumber)) throw new HttpError(422, 'INVALID_TRACKING_NUMBER');
```

---

## 10. API

### 10.1 수동 새로고침
- `POST /api/v1/shipments/:id/refresh`
- 한 배송에 **1분에 한 번만** 된다. 넘으면 `429` `TRACKING_REFRESH_TOO_SOON`.
- 권한: 기존 권한 `shipments:write`로 검사한다. **새 권한은 만들지 않는다.**
- 동작: 해당 배송 1건으로 trackhub 배치 API를 호출하고 7.1과 같은 방식으로 반영한 뒤 최신 상태와 이벤트를 돌려준다.

### 10.2 오류 코드

| 코드 | HTTP | 상황 |
|---|---|---|
| `INVALID_TRACKING_NUMBER` | 422 | 송장 형식이 택배사 형식과 맞지 않음 |
| `TRACKING_REFRESH_TOO_SOON` | 429 | 같은 배송을 1분 안에 다시 새로고침 |
| `CARRIER_NOT_SUPPORTED` | 422 | 1차 범위 밖 택배사 |

---

## 11. 구매자 알림

- `out_for_delivery`와 `delivered`로 바뀔 때만 알림톡 `delivery-status`를 보낸다.
- 두 시점에만 보내는 이유: 모든 이벤트를 보내면 주문당 평균 6.3건이 된다.
- 알림톡 변수: `buyerName`, `carrierName`, `trackingNumber`, `statusText`.

---

## 12. 장애 대응

- trackhub 호출이 **5분 넘게 연속으로 실패**하면 서킷 브레이커를 열고 **30분 뒤에** 다시 시도한다.
- 그동안 화면에는 마지막 상태와 **'갱신 지연'** 표시를 보여 준다.
- 기준은 trackhub의 SLA(월 99.5%)를 참고했다.
- `429`는 지수 백오프로 재시도하고, 서킷 브레이커 판단에서 별도로 다룬다(한도 초과는 장애가 아님).

---

## 13. 기존 코드 수정

| 위치 | 수정 내용 |
|---|---|
| `ShipmentService.register()` | 송장 형식 검사 추가 (9장) |
| `OrderStatusService.transition()` | `delivered` 전이 추가 (8장) |

---

## 14. 프론트엔드

- 주문 상세 화면에 배송 타임라인 `ShipmentTimeline`을 넣는다.
- 추가할 것:
  - `ShipmentTimeline`: `shipment_events`를 시간순으로 표시. 서킷 브레이커가 열려 있으면 마지막 상태와 '갱신 지연' 표시.
  - `RefreshTrackingButton`: 판매자용 수동 새로고침. `TRACKING_REFRESH_TOO_SOON` 응답 시 안내 문구.
  - 훅 `useShipmentEvents`: 배송 이벤트 조회와 새로고침 후 재조회.

---

## 15. 설정

| 이름 | 값 | 설명 |
|---|---|---|
| `TRACKHUB_API_KEY` | 시크릿 `shopdesk/prod/trackhub` | API 키 |
| `TRACKHUB_BASE_URL` | 환경별 | trackhub 주소 |
| `TRACKING_POLL_INTERVAL_MINUTES` | `45` | 폴링 주기 |
| `TRACKING_BATCH_SIZE` | `100` | 묶음 크기 |
| `TRACKING_MAX_AGE_DAYS` | `21` | 조회 기한 |
| `SHIPMENT_TRACKING_ENABLED` | 기본값 꺼짐 | 기능 플래그 |

---

## 16. 출시와 되돌리기

### 16.1 전제
- **예산 승인(팀 리드) 전에는 운영에서 켜지 않는다.**

### 16.2 출시 순서
1. 마이그레이션 `migrations/20261215_add_shipment_tracking.ts` 적용
2. `aws secretsmanager create-secret --name shopdesk/prod/trackhub`로 시크릿 등록
3. `npm run job:register -- shipment-tracking`으로 스케줄 등록
4. 기능 플래그 `SHIPMENT_TRACKING_ENABLED`를 켜고 `cj`를 먼저 켠다.
5. 4일 뒤 `hanjin`을 켠다.
6. 다시 4일 뒤 `lotte`를 켠다.

### 16.3 빠진 기간 재조회
```bash
scripts/retrack-shipments.ts --since 2026-12-01
```

### 16.4 되돌리기
1. 플래그 `SHIPMENT_TRACKING_ENABLED`를 끈다.
2. 스케줄을 지운다:
   ```bash
   npm run job:remove -- shipment-tracking
   ```

---

## 17. 모니터링

- 메트릭 추가: `tracking_poll_total`, `tracking_lag_seconds`
- 알람: 마지막 조회 후 2시간이 넘은 배송이 200건을 넘으면 알람을 보낸다.
- 대시보드: Grafana `shopdesk / shipment-tracking`

---

## 18. 테스트

### 18.1 위치
- 단위 테스트: `src/shipments/tracking/tracking.service.spec.ts`
- E2E: `test/e2e/shipment-tracking.e2e-spec.ts`
- trackhub 모의 서버: `test/mocks/trackhub-server.ts`

### 18.2 E2E 시나리오 (6개)

| # | 시나리오 | 확인할 것 |
|---|---|---|
| 1 | 정상 흐름 | `IN_TRANSIT` → `OUT_FOR_DELIVERY` → `DELIVERED`, 알림톡 2번, 주문 `delivered`, 10일 타이머 |
| 2 | 중복 이벤트 | 같은 이벤트가 두 번 와도 `shipment_events`에 1건 |
| 3 | 잘못된 송장 | `422` `INVALID_TRACKING_NUMBER` |
| 4 | 조회 기한 만료 | 발송 후 28일 지난 건이 `tracking_expired`가 되고 조회 대상에서 빠짐 |
| 5 | trackhub 429 | 지수 백오프로 재시도 후 성공 |
| 6 | 서킷 브레이커 | 5분 넘게 연속 실패 시 열림, 30분 뒤 재시도, '갱신 지연' 표시 |

### 18.3 단위 테스트 케이스 (추가)
- 상태 매핑: 9가지 상태 각각. 매핑 없는 5개(`ACCEPTED`, `PICKED_UP`, `AT_HUB`, `RETURNED`, `UNKNOWN`)는 내부 상태 유지.
- 송장 형식: cj/hanjin 9·10·12·13자리, lotte 11·12자리, 숫자 아닌 문자 포함.
- 지원하지 않는 택배사 → `CARRIER_NOT_SUPPORTED`.
- 수동 새로고침 1분 제한 → `TRACKING_REFRESH_TOO_SOON`.
- 알림은 `out_for_delivery`, `delivered`에서만 발송.
- trackhub 요청 본문에 수령인 이름·주소가 없음.

### 18.4 완료 기준
- 스테이징에서 **배송 중 5만 건을 45분 안에 한 바퀴** 조회한다.
- 배송 모듈 테스트 커버리지(현재 58%)는 새 코드로 낮아지지 않게 한다.

---

## 19. 작업 분해와 일정

- 백엔드: 권도현 님, **2026-12-24까지** (6일)
- 프론트: 신유나 님, **2026-12-29까지** (3일)

### 19.1 백엔드 (6일)
1. 마이그레이션 `migrations/20261215_add_shipment_tracking.ts`, `carriers.trackhub_code` 채우기
2. trackhub 클라이언트 (`POST /v1/trackings/batch`, 429 지수 백오프, 서킷 브레이커)
3. 상태 매핑, `TrackingService.apply`, `shipment_events` 저장
4. BullMQ `shipment-tracking` 반복 작업, 워커 동시 실행 4, 21일 만료 처리
5. `ShipmentService.register()` 송장 검사, `OrderStatusService.transition()` `delivered` 전이와 10일 타이머
6. `POST /api/v1/shipments/:id/refresh`, 알림톡 `delivery-status`, 메트릭·알람, 테스트, 모의 서버, `scripts/retrack-shipments.ts`

### 19.2 프론트 (3일)
1. `useShipmentEvents` 훅
2. `ShipmentTimeline` (주문 상세 화면, '갱신 지연' 표시 포함)
3. `RefreshTrackingButton` (오류 코드 처리)

---

## 20. 위험과 미해결 사항

| 항목 | 내용 | 대응 |
|---|---|---|
| 예산 | 월 약 169만 원 (호출당 22원) | 팀 리드 승인 전 운영에서 켜지 않음 |
| 자동 구매 확정 기준 | 배송 완료 vs 구매자 수령 확인 미정 | 서지안 님 답변(2026-12-10까지) 후 반영 |
| lotte 지연 | 최대 6시간 늦게 바뀐다는 말, 미확인 | 마지막에 켜고 `tracking_lag_seconds`로 확인 |
| `UNKNOWN` 응답 | 샌드박스 30개 중 3개 | 매핑 없음 → 상태 유지, 이벤트만 저장 |
| 호출 한도 | 분당 300회 | 동시 실행 4, 429 지수 백오프 |
| trackhub 장애 | SLA 월 99.5% | 서킷 브레이커, '갱신 지연' 표시 |

---

## 부록 A. 관계없는 발견 (이번 작업에서 다루지 않음)
- `ShipmentService`에 TODO 주석이 7개 있다.
- `carriers` 테이블에 폐업한 택배사가 2곳 남아 있다.
