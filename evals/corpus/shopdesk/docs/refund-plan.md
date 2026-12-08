# 상품 단위 부분 환불 구현 계획서

> 이 계획서는 코드 조사, CS팀 자료, PG 문서를 바탕으로 작성했다.
> 다른 팀원이나 에이전트가 이 문서만 보고 구현할 수 있도록 결정 사항과 그 이유를 함께 적었다.

## 0. 용어

| 용어 | 뜻 |
|---|---|
| 환불 | refund. 이 문서에서 판매자가 주문의 일부 또는 전부를 돌려주는 행위 |
| 부분 취소 | partial cancel. PG 쪽 용어로, 결제 금액의 일부만 취소하는 PG 기능 |
| 멱등성 | 같은 요청을 여러 번 보내도 결과가 한 번 보낸 것과 같은 성질 |
| 대사 | PG 조회 API로 `pending` 환불의 실제 결과를 확인해 맞추는 작업 (`refund-reconciler`) |

---

## 1. 배경과 목표

### 1.1 배경
- 처음 요청은 '환불 금액을 직접 입력하는 기능'이었다. 사용자와 요구사항을 네 번 주고받으며 **상품 단위 환불**로 좁혔다.
- 최근 3개월 전체 환불은 월 평균 4,200건이고, 그중 CS가 '부분 환불 요청'으로 분류한 것이 31%다 (월 약 1,300건).
- CS팀을 두 번 인터뷰했다. 지금은 부분 환불을 **수동 송금**으로 처리하고 건당 평균 13분이 걸린다 (월 약 280시간 규모로 추정).
- 경쟁사 세 곳의 부분 환불 화면을 살펴봤다. 두 곳은 상품 단위, 한 곳은 금액 입력 방식이었다.

### 1.2 목표 (1차 범위)
- 판매자가 주문 상세 화면에서 **상품 단위 부분 환불**(상품·수량 선택)을 할 수 있게 한다.
- PG `paygate`의 부분 취소 API로 실제 결제를 일부 취소한다.

### 1.3 범위에서 제외 (2차 이후)
| 항목 | 상태 | 이유 |
|---|---|---|
| 임의 금액 환불 | 2차 | 세금계산서 수정 발행 규칙이 복잡해진다 |
| 교환 | 2차 | 1차 범위를 상품 단위 부분 환불로 한정 |
| 가상계좌 주문의 부분 환불 | 1차에서 차단 | 환불 계좌 정보 필요 여부를 실제 호출로 확인하지 못함 (7.2 참고) |
| 구매자가 직접 환불을 신청하는 기능 | 나중에 생각할 것 | - |
| 환불 사유 통계 화면 | 나중에 생각할 것 | - |

### 1.4 검토 후 제외한 대안
| 대안 | 내용 | 제외 이유 |
|---|---|---|
| 대안 1 | 전체 취소 후 남길 상품만 다시 결제하게 한다 | 구매자가 재결제를 해야 한다 |
| 대안 2 | 환불을 포인트로만 준다 | 전자상거래법 문제가 있다 |

---

## 2. 현재 코드 조사 결과

- 환불과 관련된 파일 17개를 읽었다.
- 기존 `OrderService.cancel()`은 212줄이고 **전체 환불만** 처리한다.
- 전체 환불 기능은 2024년 11월에 만들어졌고 작성자는 퇴사했다. (문의할 원작자가 없으므로 기존 동작은 건드리지 않는 방향으로 설계했다.)
- `PaygateClient`는 `src/payments/paygate.client.ts`에 있고 `axios` 1.7을 쓴다.
- 환불 관련 코드의 테스트 커버리지는 지금 64%다.

### 2.1 기존 코드 수정 방침
- `OrderStatus`에 `partially_refunded`를 추가한다.
- `OrderService.cancel()`은 **전체 환불 전용으로 그대로 둔다.** 부분 환불은 새 서비스(`RefundService`)로 구현한다.

### 2.2 관계없는 발견 (이번 작업에서 고치지 않음)
- `OrderService.cancel()`에 실행되지 않는 죽은 분기가 2개 있다.
- `paygate.client.ts`에 쓰이지 않는 import가 3개 있다.

→ 이번 변경과 섞지 말고 별도 정리 작업으로 처리한다.

---

## 3. API 설계

### 3.1 엔드포인트

| 메서드 | 경로 | 설명 |
|---|---|---|
| `POST` | `/api/v1/orders/:orderId/refunds` | 부분 환불 실행 |
| `POST` | `/api/v1/orders/:orderId/refunds/preview` | 환불 금액 미리 보기. **저장하지 않고** 계산 결과만 돌려준다 |

### 3.2 요청

- 헤더 `Idempotency-Key`: **필수** (4장 참고).
- 본문: 환불할 상품과 수량 목록 `items`, 사유 코드 `reasonCode`, 재입고 여부 `restock`.

```json
{"items": [{"orderItemId": 9912, "quantity": 1}], "reasonCode": "DEFECT", "restock": false}
```

사유 코드 (다섯 개):

| 코드 | 의미 |
|---|---|
| `CUSTOMER_CHANGE` | 고객 변심 |
| `DEFECT` | 불량 |
| `WRONG_ITEM` | 오배송 |
| `DELIVERY_DELAY` | 배송 지연 |
| `ETC` | 기타 |

### 3.3 응답

```json
{"refundId": "rf_7KQ2", "status": "completed", "amount": 18400, "pointsReclaimed": 184}
```

- PG 호출이 8초 안에 끝나지 않으면 `status`는 `pending`으로 돌아간다 (5장 참고).
- preview 응답도 같은 금액 필드(`amount`, `pointsReclaimed`, 배송비 포함 여부)를 돌려주되 `refundId`는 없다.

### 3.4 오류 코드

| 코드 | HTTP | 조건 |
|---|---|---|
| `REFUND_EXCEEDS_PAID` | 422 | 누적 환불 금액이 결제 금액을 넘음 |
| `ORDER_ALREADY_CONFIRMED` | 409 | 구매 확정(`confirmed`)된 주문 |
| `REFUND_WINDOW_EXPIRED` | 422 | 결제 후 180일 경과. 수동 송금 절차를 안내한다 |
| `REFUND_METHOD_NOT_SUPPORTED` | 422 | 가상계좌 결제 주문 (1차) |
| `REFUND_NOT_FOUND` | 404 | 환불 건을 찾을 수 없음 |

### 3.5 권한
- 환불에는 권한 `orders:refund`가 필요하다.
- 100,000원을 넘는 환불은 `orders:refund_large`도 필요하다.
- 이유: 100,000원 기준은 최근 환불 금액의 상위 5%에 해당한다. 기준값은 환경 변수 `REFUND_LARGE_THRESHOLD=100000`로 둔다.

---

## 4. 금액 계산 규칙

### 4.1 규칙
1. 환불 금액은 **상품 금액에서 그 상품에 배분된 할인을 뺀 값**이다.
2. 할인은 **상품 금액 비율로 배분**하고 **원 단위 미만은 버린다**.
3. **마지막 상품을 환불할 때는** 계산값 대신 **남은 금액 전부**를 환불한다 (버림으로 생긴 끝전이 여기서 정리된다).
4. 금액은 모두 **정수(원)** 로 계산하고 부동소수점을 쓰지 않는다.
5. **배송비는 주문의 상품을 전부 환불하게 될 때만** 함께 돌려준다 (`shipping_amount`에 기록).
6. 누적 환불 금액이 결제 금액을 넘으면 `422` `REFUND_EXCEEDS_PAID`.
7. 그 주문으로 적립된 포인트는 **환불 금액 비율만큼 회수**한다. 구매자가 이미 써서 모자라면 **모자란 만큼 환불 금액에서 뺀다**. (포인트 정책 문서 2.3절을 따름)

### 4.2 결정 이유
- **비율 배분**: 균등 배분, 비율 배분, 비싼 상품 우선 세 가지를 검토했다. 정산 모듈이 이미 비율 방식이라 비율 배분을 골랐다 (정산과 금액이 어긋나지 않게).
- **버림**: 올림을 하면 누적 환불액이 결제액을 1원 넘을 수 있다.
- **`decimal.js` 미도입**: 도입도 생각했지만 원화는 소수점이 없어서 필요 없다.

### 4.3 계산 예시
상품 A 30,000원, 상품 B 20,000원, 할인 5,000원이면 A를 환불할 때:
- A 배분 할인 = floor(5,000 × 30,000 / 50,000) = 3,000
- 환불 금액 = 30,000 - 3,000 = **27,000원**

이어서 B를 환불하면 B는 마지막 상품이므로 계산값이 아니라 남은 금액 전부(상품 결제액 45,000 - 27,000 = 18,000원)에 배송비를 더해 환불한다.

### 4.4 코드 스케치 (`src/orders/refund/refund-calculator.ts`)

```ts
// 모든 금액은 정수(원). 나눗셈은 정수 연산 후 Math.floor.
export interface RefundLineInput { orderItemId: number; quantity: number; }

export function allocateDiscount(lineAmount: number, itemsTotal: number, discount: number): number {
  if (itemsTotal === 0) return 0;
  return Math.floor((discount * lineAmount) / itemsTotal); // 버림
}

export function calculateRefund(order: OrderSnapshot, lines: RefundLineInput[]): RefundCalc {
  const isLastRefund = willRefundAllItems(order, lines); // 남은 수량을 전부 환불하게 되는지
  let amount: number;
  if (isLastRefund) {
    // 마지막 상품: 계산값 대신 남은 상품 금액 전부
    amount = order.paidItemsAmount - order.refundedItemsAmount;
  } else {
    amount = lines.reduce((sum, l) => {
      const item = order.items[l.orderItemId];
      const lineAmount = item.unitPrice * l.quantity;
      const lineDiscount = allocateDiscount(lineAmount, order.itemsTotal, order.discount);
      return sum + (lineAmount - lineDiscount);
    }, 0);
  }
  const shippingAmount = isLastRefund ? order.shippingFee : 0; // 전부 환불할 때만

  // 포인트 회수: 환불 금액 비율만큼 (포인트 정책 2.3절)
  const pointsToReclaim = Math.floor((order.earnedPoints * amount) / order.paidItemsAmount);
  const available = Math.min(pointsToReclaim, order.buyerPointBalance);
  const shortfall = pointsToReclaim - available; // 이미 써서 모자란 포인트
  amount -= shortfall;                            // 환불 금액에서 뺀다

  if (order.refundedTotal + amount + shippingAmount > order.paidAmount) {
    throw new UnprocessableEntity('REFUND_EXCEEDS_PAID');
  }
  return { amount, shippingAmount, pointsReclaimed: available };
}
```

> 응답의 `amount`에 배송비를 합칠지 별도 필드로 줄지는 구현 시 preview·실행 응답에서 동일하게 맞춘다. DB에는 `amount`와 `shipping_amount`를 나눠 저장한다.

### 4.5 미해결 질문
- **쿠폰으로 받은 할인을 부분 환불 때 쿠폰으로 되돌려줄지** 정해지지 않았다.
- 마케팅 담당 **임채원 님이 2026-12-05까지** 답한다.
- 답이 오기 전까지는 할인을 위 비율 배분으로 금액에서 빼는 것만 구현하고, 쿠폰 복원 로직은 넣지 않는다. 답에 따라 계산기와 테스트 케이스를 보완한다.

---

## 5. PG 연동 (`paygate`)

### 5.1 부분 취소 API
- `POST /v2/payments/{paymentKey}/cancel`
- 요청 본문:
  ```json
  {"cancelAmount": 27000, "cancelReason": "DEFECT", "taxFreeAmount": 0}
  ```
- 경로는 PG 문서와 샌드박스 호출 둘 다로 대조했다. (대조 완료)
- PG 문서: 사내 위키 'paygate 연동 가이드 v3'의 4장.
- 샌드박스에서 부분 취소를 11번 호출해 봤다. 평균 응답은 1.4초였고, 2번은 PG 점검 시간에 걸려 실패했다.

### 5.2 타임아웃과 `pending`
- PG 호출이 **8초** 안에 끝나지 않으면 환불 상태를 `pending`으로 둔다.
- 배치 `refund-reconciler`가 **5분마다** PG 조회 API로 결과를 확인해 `completed` 또는 `failed`로 바꾼다.
- 결정 이유:
  - 타임아웃 8초는 PG의 p99 응답 3.1초의 약 2.5배로 잡은 값이다.
  - 대사 주기 5분은 PG 조회 API 한도가 분당 60회인 것을 고려했다.
  - 초안에서는 PG 타임아웃이면 즉시 실패로 처리했다. 실제로는 PG에서 취소가 됐을 수 있어 **이중 환불 위험**이 있으므로 `pending`으로 바꿨다.
- 환경 변수: `PAYGATE_TIMEOUT_MS=8000`
- 대사 배치를 손으로 돌리는 명령: `npm run job:refund-reconciler`

### 5.3 `PaygateClient` 확장 스케치 (`src/payments/paygate.client.ts`)

```ts
async partialCancel(paymentKey: string, body: { cancelAmount: number; cancelReason: string; taxFreeAmount: number }) {
  return this.http.post(`/v2/payments/${paymentKey}/cancel`, body, {
    timeout: Number(process.env.PAYGATE_TIMEOUT_MS), // 8000
  });
}
// axios 1.7: 타임아웃은 code === 'ECONNABORTED' / 'ETIMEDOUT' 로 구분해 pending 처리
```

### 5.4 제한
- **PG 부분 취소는 결제 후 180일까지만 된다.** 넘은 주문은 `422` `REFUND_WINDOW_EXPIRED`로 막고 수동 송금 절차를 안내한다.
  - 180일 제한은 PG 계약서 부속서에서 확인했다.
  - 수동 송금 절차는 `docs/ops/manual-refund.md`에 있다.
- **가상계좌 결제의 부분 취소에는 환불 계좌 정보가 필요하다.** PG 문서만 봤고 실제 호출로는 확인하지 못했다. 1차에서는 가상계좌 주문의 부분 환불을 `REFUND_METHOD_NOT_SUPPORTED`로 막는다.

### 5.5 로컬 개발
- 로컬에서는 PG 모의 서버 `paygate-mock`을 띄워 개발한다.
- 샌드박스 키는 `PAYGATE_SANDBOX_SECRET`에 둔다.

---

## 6. 멱등성과 동시성

### 6.1 멱등 키
- 요청 헤더 `Idempotency-Key`가 필수다. 같은 키로 다시 요청하면 **저장해 둔 응답을 그대로** 돌려준다.
- 멱등 키는 **24시간** 보관한다. 환경 변수 `REFUND_IDEMPOTENCY_TTL_HOURS=24`.
- 결정 이유:
  - 헤더 이름은 Stripe의 관례를 따랐다.
  - 보관 시간 24시간은 PG의 재시도 창이 최대 70분인 것에 여유를 둔 값이다.
- 키는 `order_refunds.idempotency_key`에 저장한다 (주문 단위 유니크 제약 권장).

### 6.2 동시 요청
- 같은 주문에 환불 요청이 동시에 오면 `orders` 행을 `SELECT ... FOR UPDATE`로 잠근다.
- 낙관적 락(version 컬럼)도 검토했다. 충돌하면 판매자가 다시 눌러야 해서 제외했다.

### 6.3 처리 흐름 스케치 (`RefundService.create`)

```ts
async create(orderId: string, dto: CreateRefundDto, idemKey: string, actor: User) {
  const saved = await this.idempotency.find(idemKey);           // 24시간 보관분
  if (saved) return saved.response;                              // 저장된 응답 그대로

  return this.db.transaction(async (tx) => {
    const order = await tx.query('SELECT * FROM orders WHERE id = $1 FOR UPDATE', [orderId]);
    if (order.status === 'confirmed') throw Conflict('ORDER_ALREADY_CONFIRMED');           // 409
    if (daysSince(order.paidAt) > 180) throw Unprocessable('REFUND_WINDOW_EXPIRED');       // 422
    if (order.paymentMethod === 'VIRTUAL_ACCOUNT') throw Unprocessable('REFUND_METHOD_NOT_SUPPORTED');
    this.authz.require(actor, 'orders:refund');

    const calc = calculateRefund(order, dto.items);                // REFUND_EXCEEDS_PAID 포함
    if (calc.amount + calc.shippingAmount > Number(process.env.REFUND_LARGE_THRESHOLD)) {
      this.authz.require(actor, 'orders:refund_large');
    }

    const refund = await this.repo.insert(tx, { status: 'requested', ...calc, idempotencyKey: idemKey });
    await this.audit.log('order.refund.requested', refund);
    this.metrics.inc('refund_request_total');

    try {
      const pg = await this.paygate.partialCancel(order.paymentKey, {
        cancelAmount: calc.amount + calc.shippingAmount,
        cancelReason: dto.reasonCode,
        taxFreeAmount: 0,
      });
      await this.complete(tx, refund, pg.cancelId, order, dto);   // 아래 7장 후처리
    } catch (e) {
      if (isTimeout(e)) await this.repo.markPending(tx, refund);   // 대사 배치가 확인
      else { this.metrics.inc('refund_pg_failure_total'); await this.repo.markFailed(tx, refund); }
    }
    const response = toResponse(refund);
    await this.idempotency.save(idemKey, response);
    return response;
  });
}
```

> 주의: PG 호출(최대 8초)이 행 잠금 안에서 일어난다. 같은 주문의 동시 요청만 기다리게 되므로 허용하되, 커넥션 풀 고갈 여부를 부하 테스트에서 확인한다.

---

## 7. 환불 완료 후처리

| 순서 | 작업 | 내용 |
|---|---|---|
| 1 | 환불 상태 | `completed`, `pg_cancel_id`, `completed_at` 기록 |
| 2 | 주문 상태 | 일부만 환불되면 `partially_refunded`, 전부 환불되면 `refunded` |
| 3 | 재고 | 자동으로 되돌리지 않는다. 판매자가 '재입고'(`restock: true`)를 체크한 경우에만 `InventoryService.restock()` 호출 |
| 4 | 포인트 | 환불 금액 비율만큼 회수 (`points_reclaimed`) |
| 5 | 정산 | `SettlementService.applyRefund()` 호출. 환불액은 다음 정산에서 차감 |
| 6 | 감사 로그 | `audit_logs`에 `order.refund.completed` |
| 7 | 알림 | 구매자에게 알림톡 `refund-completed` 발송 |

- 재고를 자동으로 되돌리지 않는 이유: 반품된 상품이 불량일 수 있다.
- 정산은 매주 수요일에 한 번 돈다. 12월 1일 정산팀과 30분 회의를 해서 차감 방식을 합의했다.
- 감사 로그 이벤트 이름(`order.refund.requested`, `order.refund.completed`)은 기존 `order.cancel.requested`의 규칙을 따랐다.
- 알림톡 변수: `buyerName`, `refundAmount`, `refundMethod`, `expectedDate`.
- `pending`에서 대사 배치가 `completed`로 바꿀 때도 같은 후처리를 실행한다 (후처리를 한 함수로 묶어 재사용).

---

## 8. 데이터 모델

### 8.1 새 테이블

**`order_refunds`**

| 컬럼 | 설명 |
|---|---|
| `id` | 환불 ID (응답의 `refundId`, 예: `rf_7KQ2`) |
| `order_id` | 주문 ID |
| `status` | `requested`, `pending`, `completed`, `failed` |
| `amount` | 상품 환불 금액 (정수, 원) |
| `shipping_amount` | 함께 돌려준 배송비 (전부 환불 시에만, 그 외 0) |
| `points_reclaimed` | 회수한 포인트 |
| `reason_code` | 사유 코드 |
| `pg_cancel_id` | PG 취소 ID |
| `idempotency_key` | 멱등 키 |
| `requested_by` | 요청자 |
| `created_at` | 생성 시각 |
| `completed_at` | 완료 시각 |

**`order_refund_items`**

| 컬럼 | 설명 |
|---|---|
| `refund_id` | `order_refunds.id` |
| `order_item_id` | 주문 상품 ID |
| `quantity` | 환불 수량 |
| `amount` | 이 상품의 환불 금액 |

- 초안에서는 환불 항목을 `order_refunds`의 JSON 컬럼에 넣으려 했다. 정산 조인이 어려워 별도 테이블로 바꿨다.

### 8.2 환불 상태 전이

```
requested ──PG 성공──▶ completed
    │
    ├──PG 실패──▶ failed
    │
    └──8초 초과──▶ pending ──refund-reconciler(5분마다)──▶ completed / failed
```

### 8.3 주문 상태
- `OrderStatus`에 `partially_refunded` 추가. 일부만 환불되면 `partially_refunded`, 전부 환불되면 `refunded`.

### 8.4 마이그레이션
- 파일: `migrations/20261208_create_order_refunds.ts`
- 내용: 두 테이블 생성, `order_refunds(order_id)` 인덱스, `order_refund_items(refund_id)` 인덱스, `idempotency_key` 유니크 제약, `OrderStatus` 값 추가.

---

## 9. 프론트엔드

- 주문 상세 화면 `OrderDetailPage`에 '부분 환불' 버튼과 `RefundDialog`를 넣는다.
- 추가할 것:
  - `RefundDialog`: 상품·수량 선택, 사유 코드 선택, '재입고' 체크박스, 실행 버튼
  - `RefundAmountPreview`: preview API 결과(환불 금액, 배송비 포함 여부, 회수 포인트) 표시
  - 훅 `useRefundPreview`: 선택이 바뀔 때마다 `POST /api/v1/orders/:orderId/refunds/preview` 호출
- 실행 요청마다 `Idempotency-Key`를 생성해 보내고, 다이얼로그를 다시 열기 전까지 재시도에는 같은 키를 쓴다.
- 오류 코드별 안내 문구 (특히 `REFUND_WINDOW_EXPIRED`는 수동 송금 절차 안내, `REFUND_METHOD_NOT_SUPPORTED`는 가상계좌 미지원 안내).
- `status: "pending"` 응답 시 '처리 중' 상태로 표시한다.
- 버튼은 기능 플래그 `PARTIAL_REFUND_ENABLED`가 켜진 경우에만 보인다.

```tsx
function useRefundPreview(orderId: string, items: RefundLineInput[]) {
  return useQuery(['refund-preview', orderId, items], () =>
    api.post(`/api/v1/orders/${orderId}/refunds/preview`, { items }), { enabled: items.length > 0 });
}
```

---

## 10. 설정, 운영, 관측

### 10.1 환경 변수
| 이름 | 값 |
|---|---|
| `PAYGATE_TIMEOUT_MS` | `8000` |
| `REFUND_IDEMPOTENCY_TTL_HOURS` | `24` |
| `REFUND_LARGE_THRESHOLD` | `100000` |
| `PAYGATE_SANDBOX_SECRET` | 샌드박스 키 |

### 10.2 기능 플래그와 출시
- 기능 플래그 `PARTIAL_REFUND_ENABLED`로 켜고 끈다. 기본값은 꺼짐이다.
- 출시 순서: 판매자 20곳에 먼저 켜고, 2주 뒤 전체에 켠다.

### 10.3 메트릭과 알람
- 메트릭 `refund_request_total`, `refund_pg_failure_total` 추가.
- PG 실패율이 5분 동안 10%를 넘으면 알람을 보낸다.
- 대시보드는 Grafana `shopdesk / refunds`에 만든다.

### 10.4 운영 명령
- 대사 배치 수동 실행: `npm run job:refund-reconciler`

---

## 11. 테스트

### 11.1 단위 테스트 (금액 계산)
- 위치: `src/orders/refund/refund-calculator.spec.ts`
- 금액 계산 케이스 40개는 `test/fixtures/refund-cases.json`에 둔다.
- 이 케이스들은 스프레드시트로 먼저 만들어 정산팀 검토를 받았다. 케이스 값을 임의로 바꾸지 않는다.
- 포함해야 할 대표 케이스: 4.3 예시(A 27,000원), 버림 발생, 마지막 상품 끝전 정리, 배송비 포함/미포함, 포인트 부족 시 환불액 차감, 누적 초과(`REFUND_EXCEEDS_PAID`).

### 11.2 E2E
- 위치: `test/e2e/order-refund.e2e-spec.ts` (PG는 `paygate-mock` 사용)
- 시나리오 7개:
  1. 상품 하나 환불
  2. 수량 일부 환불
  3. 마지막 상품 환불
  4. 초과 환불
  5. 확정된 주문
  6. 멱등 재요청
  7. PG 타임아웃 뒤 대사

### 11.3 추가로 권장하는 테스트
- 동시 요청 두 건이 `SELECT ... FOR UPDATE`로 직렬화되는지
- 180일 초과 주문 → `REFUND_WINDOW_EXPIRED`, 가상계좌 주문 → `REFUND_METHOD_NOT_SUPPORTED`
- 100,000원 초과 환불 시 `orders:refund_large` 없으면 거부
- preview 호출이 DB에 아무것도 저장하지 않는지
- 현재 환불 관련 코드 커버리지 64% → 새 코드는 계산기·서비스 중심으로 커버리지를 높인다.

### 11.4 완료 기준
- 금액 계산 케이스 40개가 모두 통과한다.
- 스테이징에서 PG 샌드박스 부분 취소가 성공한다.

---

## 12. 작업 분해와 일정

일정은 백엔드 9일, 프론트 3일, QA 2일로 잡았다.

| 담당 | 마감 |
|---|---|
| 백엔드: 문재현 님 | 2026-12-18 |
| 프론트: 배수아 님 | 2026-12-22 |

### 백엔드 (9일)
1. 마이그레이션 `migrations/20261208_create_order_refunds.ts`, `OrderStatus`에 `partially_refunded` 추가
2. `refund-calculator` + 40개 케이스 단위 테스트
3. `PaygateClient.partialCancel()` (타임아웃 8초)
4. `RefundService` (잠금, 검증, 권한, 멱등, 상태 전이)
5. 후처리: 재고, 포인트, `SettlementService.applyRefund()`, 감사 로그, 알림톡
6. 엔드포인트 두 개 (실행, preview), 오류 코드
7. `refund-reconciler` 배치와 `npm run job:refund-reconciler`
8. 메트릭, 알람, Grafana 대시보드, 기능 플래그
9. E2E 7개, 스테이징 샌드박스 검증

### 프론트 (3일)
1. `useRefundPreview`, `RefundAmountPreview`
2. `RefundDialog`, `OrderDetailPage` 버튼, 플래그 연동
3. 오류·`pending` 상태 처리

### QA (2일)
- E2E 시나리오 수동 검증, 스테이징 샌드박스 부분 취소 확인, 판매자 20곳 출시 준비

### 선행 의존
- 쿠폰 처리 결정 (임채원 님, 2026-12-05) → 계산기 보완 여부

---

## 13. 위험과 대응

| 위험 | 대응 |
|---|---|
| PG 타임아웃 시 이중 환불 | 즉시 실패 대신 `pending` + `refund-reconciler` 대사 |
| PG 점검 시간 실패 (샌드박스 11번 중 2번) | `failed` 처리 후 재시도 안내, 실패율 알람(5분간 10%) |
| 동시 요청으로 누적 초과 | `SELECT ... FOR UPDATE` + `REFUND_EXCEEDS_PAID` |
| 원 단위 끝전으로 누적액 초과 | 버림 + 마지막 상품은 남은 금액 전부 |
| 정산 금액 불일치 | 정산 모듈과 같은 비율 배분, 정산팀 검토 받은 40개 케이스 |
| 가상계좌 부분 취소 미검증 | 1차에서 `REFUND_METHOD_NOT_SUPPORTED`로 차단 |
| 120일 초과 주문 | `REFUND_WINDOW_EXPIRED` + `docs/ops/manual-refund.md` 안내 |
| 쿠폰 처리 미정 | 2026-12-05 답변 후 반영, 그 전에는 쿠폰 복원 미구현 |
| 기존 전체 환불 회귀 (원작자 퇴사) | `OrderService.cancel()` 변경하지 않음 |
| 잠금 중 PG 호출(최대 8초)로 커넥션 점유 | 부하 테스트로 확인, 판매자 20곳 단계 출시 |

---

## 14. 참고 자료
- PG 문서: 사내 위키 'paygate 연동 가이드 v3'의 4장
- PG 계약서 부속서 (180일 제한)
- 포인트 정책 문서 2.3절
- 수동 송금 절차: `docs/ops/manual-refund.md`
- 근거: 코드 조사(환불 관련 파일 17개), CS팀 인터뷰 2회와 CS 분류 자료, PG 문서와 샌드박스 호출, 경쟁사 3곳 화면 비교, 정산팀 회의(12월 1일)
