# 주문 내역 CSV 내보내기 구현 계획서

> 이 계획서는 코드베이스 조사와 사용자와의 논의를 바탕으로 작성했다.
> 이 문서에서 '내보내기'는 export, '작업'은 job을 뜻한다.

## 0. 요약

- 판매자가 주문 내역을 CSV 파일로 내려받는 기능을 만든다.
- 요청을 받으면 비동기 작업(BullMQ 큐 `order-export`)으로 등록하고 `202`와 `exportId`를 돌려준다.
- 워커가 읽기 전용 복제본에서 커서 기반으로 5,000행씩 읽어 CSV(BOM이 붙은 UTF-8)로 만들고, 스트림으로 S3 버킷 `shopdesk-exports`에 올린다.
- 완료되면 이메일(`order-export-ready`)을 보내고, 판매자는 유효 시간 15분짜리 서명된 URL로 내려받는다. 파일은 7일 뒤 지운다.
- 기능 플래그 `ORDER_EXPORT_ENABLED`(기본값 꺼짐)로 단계적으로 출시한다.

| 담당 | 범위 | 마감 |
|---|---|---|
| 정하린 님 | 백엔드 | 2026-12-11 |
| 오지후 님 | 프론트 | 2026-12-15 |
| 한서윤 님(기획) | 미해결 질문 답변: 취소·환불 주문 포함 여부 | 2026-12-03 |

---

## 1. 배경과 범위

### 1.1 요구사항이 정해진 과정

- 사용자와 요구사항을 세 번 주고받았다. 처음 요청은 '주문 엑셀 다운로드'였고, 논의하면서 CSV로 좁혔다.

### 1.2 1차 범위

- 포함: 주문 내역 CSV 내보내기뿐이다.
- 제외(2차로 미룸):
  - 엑셀(xlsx) 형식 — 50만 행짜리 xlsx는 만드는 데 메모리가 1GB 넘게 필요하다. 워커 컨테이너 메모리 한도(512MB)를 넘으므로 1차에서 뺐다.
  - 정기 예약 내보내기.

### 1.3 범위 밖(나중에 생각할 것)

- 상품과 정산 내역도 같은 방식으로 내보낼 수 있다. 다만 공통 `ExportModule`로 뽑는 일은 이번 범위가 아니다. 이번에는 `OrderExportModule` 안에 두되, 나중에 뽑기 쉽도록 S3 업로드·CSV 생성 부분을 주문 도메인 로직과 분리해 둔다.
- 주문이 아주 많은 판매자를 위한 분할 파일(zip).

### 1.4 미해결 질문

| 질문 | 담당 | 기한 | 구현 영향 |
|---|---|---|---|
| 취소·환불된 주문을 내보내기에 포함할지 | 기획 한서윤 님 | 2026-12-03 | `status` 필터 기본값과 허용 값 목록이 달라진다. 답이 오기 전에는 상태 필터를 설정값/상수 한 곳에서 관리해, 답에 따라 그 한 곳만 바꾸면 되게 만든다. |

---

## 2. 현재 코드베이스 조사 결과

`src/orders/` 아래 파일 34개를 먼저 읽었다.

| 대상 | 내용 |
|---|---|
| `OrdersController` | 엔드포인트 11개, 전부 동기 방식 |
| `GET /api/v1/orders` (기존 주문 목록 API) | 페이지당 최대 100건, 오프셋 방식 |
| `OrderRepository` | TypeORM `QueryBuilder` 사용, 메서드 9개 |
| 주문 모듈 이력 (`git log`) | 2024년 8월에 만들어짐, 최근 6개월 동안 커밋 41개 |
| 프론트 주문 목록 화면 | `src/pages/orders/OrderListPage.tsx`, 412줄 |
| BullMQ | 이미 `email`, `image-resize` 두 큐에서 사용. 큐 설정은 `src/queue/queue.module.ts` |
| 버전 | BullMQ 5.12, Redis 7.2 |
| `S3Service` | `src/storage/s3.service.ts`, 2025년 2월에 SDK v3로 옮겨짐. `putObject`와 `getSignedUrl`만 있음 → 스트림으로 올리는 `uploadStream()`을 추가해야 함 |
| 권한 검사 | `PermissionsGuard` 코드를 읽어서 방식 확인 |
| 주문 모듈 품질 현황 | 테스트 커버리지 71%, 린트 경고 14개 |
| CI | GitHub Actions, 주문 모듈 테스트 약 4분 |
| 로컬 환경 | Node.js 22.11, PostgreSQL 15.8, MinIO |

참고: BullMQ는 Redis 기반 작업 큐 라이브러리다.

### 2.1 스테이징 데이터 규모

- `orders` 테이블 약 820만 행, 판매자 약 3,400개.
- 주문이 가장 많은 판매자는 31만 행.

### 2.2 인덱스 (선행 작업, 경고)

> **경고**: `orders` 테이블에는 `seller_id`와 `ordered_at`의 복합 인덱스가 없다. 먼저 만들어야 하고, 운영에서는 테이블을 잠그지 않도록 `CREATE INDEX CONCURRENTLY`로 만든다.

- `EXPLAIN` 결과: `seller_id` 단일 인덱스만으로 1년 치를 읽을 때 4.8초, 복합 인덱스를 만들면 0.6초.

```sql
CREATE INDEX CONCURRENTLY idx_orders_seller_ordered_at ON orders (seller_id, ordered_at);
```

주의: `CREATE INDEX CONCURRENTLY`는 트랜잭션 안에서 실행할 수 없다. TypeORM 마이그레이션으로 넣는다면 해당 마이그레이션은 트랜잭션을 끄고(`transaction = false`) 실행해야 한다. 실패하면 `INVALID` 인덱스가 남을 수 있으니 확인 후 `DROP INDEX CONCURRENTLY`로 지우고 다시 만든다.

---

## 3. 방식 결정과 이유

### 3.1 동기 → 비동기

계획 초안에서는 동기 방식이었다. 타임아웃 문제를 확인하고 비동기로 바꿨다.

### 3.2 검토한 대안

| 대안 | 내용 | 제외 이유 |
|---|---|---|
| 대안 1 | 요청을 받은 자리에서 바로 스트리밍 응답 | 게이트웨이 타임아웃이 60초라서 큰 파일은 중간에 끊김 |
| 대안 2 | 프론트가 주문 목록 API를 페이지마다 불러 CSV 생성 | 페이지당 최대 100건이라 50만 행이면 요청이 5,000번 필요 |
| 대안 3 | DB의 `COPY ... TO`로 직접 내보내기 | 복제본 권한 문제와 마스킹 처리가 어려움 |
| **결정** | 비동기 작업. API는 작업을 등록하고 `202`와 `exportId`를 돌려줌 | — |

### 3.3 그 밖의 결정

| 항목 | 결정 | 이유 |
|---|---|---|
| 작업 큐 | 기존 BullMQ (SQS도 검토) | BullMQ를 이미 운영하고 있음 |
| 파일 저장 | S3 (초안은 DB BLOB) | DB에 큰 파일을 넣지 않음, 서명된 URL로 바로 내려받기 가능 |
| 메모리 | 스트리밍 필수 | 워커 컨테이너 메모리 한도 512MB. 전체를 메모리에 올리지 않음 |
| CSV 라이브러리 | `csv-stringify` (`fast-csv`, `papaparse`와 비교) | 스트림 지원과 주간 다운로드 수. 주간 다운로드 `csv-stringify` 약 310만, `fast-csv` 약 190만 |
| 인코딩 | BOM이 붙은 UTF-8 | 엑셀에서 한글이 깨지지 않게. 엑셀 2019와 365에서 직접 열어 확인: BOM이 없으면 둘 다 한글이 깨짐 |
| 배치 크기 | 5,000 | 아래 실험 결과 |
| 진행 상태 확인 | 3초 간격 폴링 | 기존 `image-resize` 진행 표시와 같은 값. 웹소켓도 생각했지만 화면 하나를 위해 넣기에는 과함 |
| 판매자당 동시 1건 | 진행 중이면 `409` | 워커 2개를 한 판매자가 독점하지 못하게 |
| URL 유효 시간 15분 | — | 보안팀 가이드의 권장값 |
| 보관 7일 | — | CS 통계상 판매자 문의의 대부분이 요청 후 3일 안에 옴 |
| 컬럼 12개 (처음 18개) | — | 판매자 인터뷰 메모를 보고 줄임 |

### 3.4 배치 크기 실험

배치 크기는 1,000, 5,000, 20,000으로 실험해서 정했다. 50만 행 기준, 세 번 돌려 평균을 냈다(한 번은 Redis 연결이 끊겨 다시 돌렸다).

| 배치 크기 | 소요 시간 | 메모리 |
|---|---|---|
| 1,000 | 9분 40초 | 180MB |
| **5,000** | **6분 10초** | **240MB** |
| 20,000 | 5분 50초 | 610MB |

- 20,000은 가장 빠르지만 610MB로 워커 한도 512MB를 넘는다.
- 1,000은 작업 제한 시간 10분에 너무 가깝다.
- 5,000은 시간과 메모리 모두 완료 기준(10분, 400MB) 안에 여유 있게 들어온다.

부하 데이터: 주문 50만 건을 만드는 데 12분이 걸렸다. 스테이징에서 만드는 명령:

```bash
npm run seed:orders -- --seller 9001 --count 500000
```

---

## 4. 전체 흐름

```
[OrderListPage] --POST /api/v1/orders/exports--> [OrderExportController]
                                                    | 권한(orders:export) 검사
                                                    | 기간/행 수 검사, 동시 1건 검사
                                                    | order_exports 행 생성(queued)
                                                    | audit_logs: order.export.requested
                                                    | 큐 order-export 에 작업 등록
                                                    v
                                                 202 { exportId }
[워커 (concurrency 2)] <-- order-export 큐
   | 상태 running
   | 복제본(DATABASE_REPLICA_URL)에서 커서 기반 5,000행씩 읽기
   | 마스킹 / 수식 주입 방지 / 날짜 변환 → csv-stringify (BOM + UTF-8)
   | S3Service.uploadStream() → s3://shopdesk-exports/exports/{sellerId}/{exportId}.csv
   | 상태 done, row_count, file_key, finished_at 기록
   | 이메일 order-export-ready 발송
[OrderListPage] --3초마다 GET /api/v1/orders/exports/:exportId--> 상태/서명된 URL(15분)
```

---

## 5. API 명세

권한 이름은 기존 규칙 `리소스:동작`을 따랐다(비슷한 권한: `orders:read`, `orders:refund`). 엔드포인트 경로가 기존 규칙과 맞는지 `OrdersController`의 다른 경로와 대조했다. [검증됨]

### 5.1 `POST /api/v1/orders/exports` — 작업 등록

- 필요 권한: `orders:export` (없으면 `403`)
- 기능 플래그 `ORDER_EXPORT_ENABLED`가 꺼져 있으면 노출하지 않는다(404 처리 권장).

Request 본문 예시:

```json
{"from": "2026-01-01", "to": "2026-03-31", "status": ["paid", "shipped"]}
```

검사 순서:
1. 권한 `orders:export` → 없으면 `403`.
2. 기간: 한 번에 최대 366일 → 넘으면 `422` `EXPORT_RANGE_TOO_LARGE`.
3. 행 수: 해당 조건의 행 수가 최대 500,000행(`EXPORT_MAX_ROWS`) → 넘으면 `422` `EXPORT_RANGE_TOO_LARGE`. (복합 인덱스로 `COUNT(*)`를 미리 실행)
4. 판매자당 진행 중(`queued`, `running`)인 내보내기가 있으면 `409` `EXPORT_ALREADY_RUNNING`.
5. `order_exports` 행 생성, `audit_logs`에 `order.export.requested` 기록, 큐 등록.

응답: `202`

```json
{"exportId": "exp_01HZX"}
```

### 5.2 `GET /api/v1/orders/exports/:exportId` — 상태 조회

상태 조회 응답 예시:

```json
{"exportId": "exp_01HZX", "status": "done", "rowCount": 18234, "downloadUrl": "..."}
```

- `downloadUrl`은 `status`가 `done`일 때만 넣는다. 조회할 때마다 새로 서명하며 유효 시간은 15분(`EXPORT_URL_TTL_SECONDS=900`).
- 다른 판매자의 `exportId`이거나 없으면 `404` `EXPORT_NOT_FOUND`.
- 상태가 `expired`면 `410` `EXPORT_EXPIRED`.

### 5.3 오류 코드

| 코드 | HTTP | 상황 |
|---|---|---|
| `EXPORT_RANGE_TOO_LARGE` | 422 | 기간 366일 초과 또는 행 수 500,000행 초과 |
| `EXPORT_ALREADY_RUNNING` | 409 | 판매자에게 진행 중인 내보내기가 이미 있음 |
| `EXPORT_NOT_FOUND` | 404 | 없는 `exportId` |
| `EXPORT_EXPIRED` | 410 | 보관 기간(14일)이 지나 파일이 없음 |
| (권한 없음) | 403 | `orders:export` 없음 |

---

## 6. 데이터 모델

### 6.1 새 테이블 `order_exports`

마이그레이션 파일: `migrations/20261201_create_order_exports.ts` (파일 이름 형식은 기존 파일들을 보고 맞췄다).

| 컬럼 | 타입(안) | 설명 |
|---|---|---|
| `id` | varchar (예: `exp_01HZX`) | `exportId` |
| `seller_id` | bigint | 판매자 |
| `status` | varchar | `queued`, `running`, `done`, `failed`, `expired` |
| `filters` | JSONB | 요청 본문(`from`, `to`, `status`) |
| `row_count` | int, null | 내보낸 행 수 |
| `file_key` | varchar, null | S3 키 |
| `error_code` | varchar, null | 실패 원인 |
| `created_at` | timestamptz | 생성 시각 |
| `finished_at` | timestamptz, null | 완료/실패 시각 |

동시 1건 검사를 위해 `(seller_id, status)` 인덱스를 두는 것을 권장한다. 경쟁 조건을 막으려면 `status IN ('queued','running')`에 대한 부분 유니크 인덱스(`seller_id`)를 고려한다.

### 6.2 상태 전이

```
queued -> running -> done -> expired
                  \-> failed
```

### 6.3 만료 처리

- 파일은 만든 지 7일 뒤에 지운다. S3 수명 주기 규칙으로 처리한다. 규칙 이름 `expire-exports-7d`, 접두사 `exports/`. (수명 주기 규칙을 접두사 단위로 걸 수 있는지는 AWS 문서에서 확인했다.)
- `scripts/purge-exports.ts`가 매일 04:00에 돌면서 보관 기간이 지난 행의 상태를 `expired`로 바꾼다.

---

## 7. 워커와 큐

### 7.1 큐 설정

- 큐 이름: `order-export` (`src/queue/queue.module.ts`에 등록)
- 워커 동시 실행 수: 2
- 작업 옵션:

```ts
{
  attempts: 3,
  backoff: { type: 'exponential', delay: 5000 },
  removeOnComplete: 100,
}
```

- 작업 제한 시간 10분, 실패하면 최대 2번 다시 시도한다(`attempts: 3` = 최초 1회 + 재시도 2회).
- 워커를 따로 띄우는 명령:

```bash
npm run start:worker -- --queue order-export
```

### 7.2 읽기

- 조회 쿼리는 운영 DB가 아니라 읽기 전용 복제본에서 실행한다. 연결은 `DATABASE_REPLICA_URL`.
- 주문은 커서 기반으로 5,000행(`EXPORT_BATCH_SIZE=5000`)씩 읽는다. 커서 기반 페이지네이션은 마지막으로 읽은 행의 키를 기준으로 다음 묶음을 읽는 방식이다. 오프셋 방식보다 뒤쪽 페이지에서 빠르다.

> **경고**: 복제본은 최대 30초 늦을 수 있다. 인프라팀에 말로 확인한 값이고 직접 재지는 않았다. 방금 들어온 주문은 파일에 없을 수 있으니 화면에 안내 문구를 넣는다.

`OrderRepository.streamBySeller()` 스케치:

```ts
async *streamBySeller(
  sellerId: number,
  filters: { from: string; to: string; status: string[] },
  batchSize = Number(process.env.EXPORT_BATCH_SIZE ?? 5000),
): AsyncGenerator<Order[]> {
  let lastOrderedAt: Date | null = null;
  let lastId: number | null = null;
  while (true) {
    const qb = this.replica // DATABASE_REPLICA_URL 연결
      .createQueryBuilder(Order, 'o')
      .where('o.seller_id = :sellerId', { sellerId })
      .andWhere('o.ordered_at >= :from AND o.ordered_at < :to', toKstRange(filters))
      .andWhere('o.status IN (:...status)', { status: filters.status })
      .orderBy('o.ordered_at', 'ASC')
      .addOrderBy('o.id', 'ASC')
      .limit(batchSize);
    if (lastOrderedAt) {
      qb.andWhere('(o.ordered_at, o.id) > (:lastOrderedAt, :lastId)', { lastOrderedAt, lastId });
    }
    const rows = await qb.getMany();
    if (rows.length === 0) return;
    yield rows;
    const last = rows[rows.length - 1];
    lastOrderedAt = last.orderedAt;
    lastId = last.id;
  }
}
```

### 7.3 쓰기

- CSV는 `csv-stringify`로 만들고 BOM이 붙은 UTF-8로 쓴다.
- `S3Service.uploadStream()`을 추가해 스트림으로 올린다(SDK v3의 `@aws-sdk/lib-storage` `Upload` 사용 권장).
- 저장 위치: 버킷 `shopdesk-exports`(`EXPORT_BUCKET`), 키 `exports/{sellerId}/{exportId}.csv`.
- 내려받는 파일 이름: `orders_{sellerId}_{from}_{to}.csv` (서명된 URL 발급 시 `ResponseContentDisposition`으로 지정).
- 예상 파일 크기: 행당 약 220바이트, 50만 행이면 약 110MB.

워커 처리 스케치:

```ts
async process(job: Job<{ exportId: string }>) {
  const exp = await this.exports.markRunning(job.data.exportId);
  const csv = stringify({ header: true, columns: COLUMNS, bom: true });
  const upload = this.s3.uploadStream({
    bucket: process.env.EXPORT_BUCKET,
    key: `exports/${exp.sellerId}/${exp.id}.csv`,
    body: csv, // PassThrough
  });
  let rowCount = 0;
  const canSeePii = await this.perm.has(exp.requestedBy, 'orders:export_pii');
  for await (const batch of this.orders.streamBySeller(exp.sellerId, exp.filters)) {
    for (const o of batch) {
      if (!csv.write(toRow(o, { canSeePii }))) await once(csv, 'drain'); // 백프레셔
      rowCount++;
    }
  }
  csv.end();
  await upload;
  await this.exports.markDone(exp.id, { rowCount, fileKey: `exports/${exp.sellerId}/${exp.id}.csv` });
  await this.mail.send('order-export-ready', { sellerName, rowCount, downloadUrl, expiresAt });
}
```

- 실패 시: 마지막 시도까지 실패하면 상태 `failed`, `error_code` 기록, `order_export_failed_total` 증가.
- 재시도 시 같은 키로 다시 올리므로 덮어쓰기여서 안전하다.

---

## 8. CSV 형식

CSV는 쉼표로 값을 구분하는 텍스트 형식이고 RFC 4180이 사실상의 표준이다.

### 8.1 컬럼 (12개)

| 순서 | 컬럼 |
|---|---|
| 1 | 주문번호 |
| 2 | 주문일시 |
| 3 | 상태 |
| 4 | 상품명 |
| 5 | 옵션 |
| 6 | 수량 |
| 7 | 결제금액 |
| 8 | 할인금액 |
| 9 | 배송비 |
| 10 | 구매자명 |
| 11 | 연락처 |
| 12 | 배송지 |

### 8.2 값 규칙

- 날짜: `YYYY-MM-DD HH:mm:ss`, 시간대 Asia/Seoul.
- 보안(수식 주입 방지): `=`, `+`, `-`, `@`로 시작하는 값은 앞에 작은따옴표를 붙인다.
- 개인정보 마스킹(개인정보 처리방침 4.2절):
  - 구매자명은 가운데 글자를 `*`로 가린다. 예: `홍길동` → `홍*동`
  - 연락처는 가운데 네 자리를 `*`로 가린다. 예: `010-1234-5678` → `010-****-5678`
  - 권한 `orders:export_pii`가 있으면 가리지 않는다.

```ts
const FORMULA_PREFIX = /^[=+\-@]/;
export const escapeFormula = (v: string) => (FORMULA_PREFIX.test(v) ? `'${v}` : v);

export const maskName = (name: string) => {
  if (name.length < 3) return name.length === 2 ? `${name[0]}*` : name; // 2글자 처리는 4.2절 확인 필요
  const mid = Math.floor(name.length / 2);
  return name.slice(0, mid) + '*' + name.slice(mid + 1);
};

export const maskPhone = (phone: string) => phone.replace(/^(\d{2,3})-(\d{3,4})-(\d{4})$/, '$1-****-$3');
```

주의: 수식 주입 방지 규칙 때문에 음수 금액(`-`로 시작)에도 작은따옴표가 붙는다. 금액 컬럼(결제금액, 할인금액, 배송비)과 수량은 숫자 타입이므로 문자열 컬럼에만 규칙을 적용할지 구현 시 확인한다.

---

## 9. 보안·감사

- 권한 `orders:export` 필요, 없으면 `403`. 검사는 기존 `PermissionsGuard`를 그대로 쓴다.
- PII 원본 노출은 `orders:export_pii` 권한이 있을 때만.
- 감사 로그: 요청마다 `audit_logs`에 `order.export.requested` 이벤트를 남긴다.
- 다운로드는 서명된 URL(정해진 시간 동안만 쓸 수 있는 임시 접근 주소)로 하고, 유효 시간은 15분이다.
- 다른 판매자의 `exportId`는 `404` `EXPORT_NOT_FOUND`로 응답해 존재 여부를 숨긴다.

---

## 10. 알림 (이메일)

- 완료되면 판매자에게 이메일을 보낸다. 템플릿 이름 `order-export-ready`.
- 템플릿 변수: `sellerName`, `rowCount`, `downloadUrl`, `expiresAt`.
- 이메일은 기존 `email` 큐를 통해 보낸다.
- 주의: `downloadUrl`의 유효 시간이 15분이라 메일을 늦게 열면 만료된다. 메일의 링크는 서명된 URL 대신 주문 화면(상태 조회 후 새 URL 발급)으로 연결하는 방안을 함께 검토한다. `expiresAt`은 어느 만료를 뜻하는지(URL 15분/파일 7일) 템플릿 작성 시 확정한다.

---

## 11. 프론트엔드

- `OrderListPage`(`src/pages/orders/OrderListPage.tsx`, 412줄)에 '내보내기' 버튼을 넣는다.
- 추가: 컴포넌트 `ExportButton`, `ExportStatusToast`, 훅 `useOrderExport`.
- 작업 상태는 3초 간격으로 폴링한다. `done`, `failed`, `expired`에서 폴링을 멈춘다.
- 안내 문구: 복제본 지연 때문에 "방금 들어온 주문은 파일에 포함되지 않을 수 있습니다." 같은 문구를 보여 준다.
- 오류 코드별 메시지: `EXPORT_RANGE_TOO_LARGE`(기간 366일 / 500,000행 초과 안내), `EXPORT_ALREADY_RUNNING`(진행 중 작업 안내), `EXPORT_EXPIRED`(다시 요청 안내), `403`(권한 없음).
- `ORDER_EXPORT_ENABLED`가 꺼져 있으면 버튼을 숨긴다.

```ts
function useOrderExport() {
  const [exportId, setExportId] = useState<string | null>(null);
  const status = useQuery(['order-export', exportId], () => api.get(`/api/v1/orders/exports/${exportId}`), {
    enabled: !!exportId,
    refetchInterval: (data) => (data && ['done', 'failed', 'expired'].includes(data.status) ? false : 3000),
  });
  const start = (body: ExportRequest) => api.post('/api/v1/orders/exports', body).then((r) => setExportId(r.exportId));
  return { start, status };
}
```

---

## 12. 설정

환경 변수:

| 이름 | 값 |
|---|---|
| `EXPORT_BUCKET` | (`shopdesk-exports`) |
| `EXPORT_URL_TTL_SECONDS` | `900` |
| `EXPORT_MAX_ROWS` | `500000` |
| `EXPORT_BATCH_SIZE` | `5000` |
| `DATABASE_REPLICA_URL` | 읽기 전용 복제본 연결 |
| `ORDER_EXPORT_ENABLED` | 기능 플래그, 기본값 꺼짐 |

---

## 13. 작업 목록

### 13.1 백엔드 (정하린 님, 2026-12-11까지)

| # | 작업 | 산출물 |
|---|---|---|
| B1 | 복합 인덱스 생성 (가장 먼저, 운영은 `CREATE INDEX CONCURRENTLY`) | `idx_orders_seller_ordered_at` |
| B2 | `order_exports` 테이블 마이그레이션 | `migrations/20261201_create_order_exports.ts` |
| B3 | `S3Service.uploadStream()` 추가 | `src/storage/s3.service.ts` |
| B4 | `OrderRepository.streamBySeller()` 추가 (복제본, 커서 기반) | `OrderRepository` |
| B5 | CSV 변환(컬럼 12개, 날짜, 수식 주입 방지, 마스킹) | `src/orders/export/` |
| B6 | `OrderExportModule`(컨트롤러, 서비스, 워커) 작성, `OrdersModule`에 등록 | `src/orders/export/` |
| B7 | 큐 `order-export` 등록, 작업 옵션, 동시 실행 수 2 | `src/queue/queue.module.ts` |
| B8 | 엔드포인트 2개, 검사/오류 코드, 감사 로그 | — |
| B9 | 완료 이메일 `order-export-ready` | 템플릿 |
| B10 | `scripts/purge-exports.ts` (매일 04:00) + S3 수명 주기 규칙 `expire-exports-7d` | — |
| B11 | 메트릭·알람·Grafana 대시보드 | — |
| B12 | 단위 테스트, E2E 테스트 | 14장 |

### 13.2 프론트 (오지후 님, 2026-12-15까지)

| # | 작업 |
|---|---|
| F1 | `useOrderExport` 훅 (등록, 3초 폴링) |
| F2 | `ExportButton` (기간/상태 선택, 플래그 확인) |
| F3 | `ExportStatusToast` (진행/완료/실패, 다운로드 링크) |
| F4 | `OrderListPage`에 연결, 복제본 지연 안내 문구, 오류 메시지 |

---

## 14. 테스트

- 단위 테스트: `src/orders/export/order-export.service.spec.ts`
- E2E: `test/e2e/order-export.e2e-spec.ts`

### 14.1 E2E 시나리오 (6개)

| # | 시나리오 | 기대 결과 |
|---|---|---|
| 1 | 정상 내보내기 | `202` + `exportId`, 이후 `done`, `rowCount`, `downloadUrl`; 파일이 BOM으로 시작하고 컬럼 12개 |
| 2 | 권한 없음 | `orders:export` 없으면 `403` |
| 3 | 기간 초과 | 366일 초과 시 `422` `EXPORT_RANGE_TOO_LARGE` |
| 4 | 동시 요청 | 진행 중 재요청 시 `409` `EXPORT_ALREADY_RUNNING` |
| 5 | 만료된 파일 | `expired` 상태 조회 시 `410` `EXPORT_EXPIRED` |
| 6 | PII 권한에 따른 마스킹 | `orders:export_pii` 없으면 `홍*동`, `010-****-5678`; 있으면 원본 |

### 14.2 단위 테스트 케이스

- 수식 주입: `=SUM(A1)`, `+1`, `-1`, `@cmd` → 앞에 `'`가 붙음. 일반 값은 그대로.
- 마스킹: `홍길동` → `홍*동`, `010-1234-5678` → `010-****-5678`.
- 날짜: UTC 시각이 Asia/Seoul `YYYY-MM-DD HH:mm:ss`로 변환됨.
- 행 수 500,000 초과 → `EXPORT_RANGE_TOO_LARGE`.
- 없는 `exportId` → `EXPORT_NOT_FOUND` (`404`).
- 커서: 같은 `ordered_at`을 가진 행이 배치 경계에 걸려도 빠지거나 중복되지 않음.
- 쉼표, 큰따옴표, 줄바꿈이 들어간 상품명·배송지가 RFC 4180에 맞게 인용됨.

### 14.3 부하 테스트 (스테이징)

```bash
npm run seed:orders -- --seller 9001 --count 500000
```

생성 후(약 12분) 판매자 9001로 1년 치를 내보내 완료 기준을 확인한다.

CI는 GitHub Actions에서 돈다. 주문 모듈 테스트가 약 4분 걸리므로 E2E가 크게 늘리지 않도록 E2E 데이터는 작게 유지한다. 주문 모듈 커버리지(현재 71%)가 떨어지지 않게 한다.

---

## 15. 완료 기준

- 스테이징에서 50만 행 내보내기가 10분 안에 끝난다.
- 워커 메모리가 400MB를 넘지 않는다.
- E2E 시나리오 6개 통과.

---

## 16. 출시·운영

### 16.1 출시 순서

1. 운영에 복합 인덱스 생성(`CREATE INDEX CONCURRENTLY`), 마이그레이션 적용, S3 수명 주기 규칙 `expire-exports-7d`(접두사 `exports/`) 설정.
2. 워커 배포: `npm run start:worker -- --queue order-export`.
3. 기능 플래그 `ORDER_EXPORT_ENABLED`(기본값 꺼짐)를 내부 판매자 계정 5개에 먼저 켠다.
4. 1주일 뒤 전체에 켠다.

### 16.2 되돌리기

1. 플래그 `ORDER_EXPORT_ENABLED`를 끈다.
2. 큐에 남은 작업을 비운다:

```bash
npm run queue:drain -- order-export
```

### 16.3 모니터링

- 메트릭: `order_export_duration_seconds`, `order_export_failed_total`.
- 알람: 실패가 10분 동안 5건을 넘으면 보낸다.
- 대시보드: Grafana `shopdesk / order-export`.

---

## 17. 위험과 대응

| 위험 | 영향 | 대응 |
|---|---|---|
| 행 수 제한 500,000행은 가정으로 정한 값. 판매자별 실제 최대 주문 수는 운영에서 확인하지 못함 (스테이징 최대 31만 행) | 운영에서 한도를 넘는 판매자가 있으면 내보내기 불가 | 출시 전 운영 복제본에서 판매자별 최대 주문 수 확인. 값은 `EXPORT_MAX_ROWS`로 조정 가능. 근본 해결은 분할 파일(zip, 나중에) |
| 복제본 지연 최대 30초(말로 확인, 직접 측정 안 함) | 최근 주문 누락 | 화면 안내 문구. 가능하면 출시 전 복제 지연 측정 |
| 복합 인덱스 없음 | 1년 치 조회 4.8초, 부하 증가 | 가장 먼저 `CREATE INDEX CONCURRENTLY`로 생성 |
| 워커 메모리 한도 512MB | OOM | 스트리밍 + 배치 5,000(240MB) + 백프레셔 처리 |
| 작업 제한 시간 10분 | 큰 파일 실패 | 50만 행 6분 10초로 여유 있음. 재시도 최대 2번 |
| 취소·환불 주문 포함 여부 미정 | 필터 규칙 변경 | 2026-12-03 한서윤 님 답변 후 상수 한 곳만 수정 |
| 수식 주입 규칙이 음수 금액에도 적용 | 숫자가 문자열로 보임 | 숫자 컬럼은 숫자로 쓰고 문자열 컬럼에만 적용할지 결정 |
| 메일 속 URL 15분 만료 | 다운로드 실패 문의 | 메일 링크를 주문 화면으로 연결하는 방안 검토 |
| 동시 요청 경쟁 조건 | 판매자당 2건 실행 | 부분 유니크 인덱스 또는 트랜잭션 잠금 |
| 주문 모듈 린트 경고 14개, 커버리지 71% | 기존 품질 부채 | 새 코드에는 경고를 늘리지 않음 |

---

## 부록 A. 관계없는 발견 (이번 범위 아님, 별도 이슈로 등록)

- `GET /api/v1/orders/:id/timeline`에 N+1 쿼리가 있다.
- `order.entity.ts`에 쓰이지 않는 컬럼 `legacy_code`가 있다.
