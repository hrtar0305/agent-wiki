# 주문 검색 개선 구현 계획서 (주문 검색 V2)

> 이 계획서는 느린 쿼리 로그, 스테이징 실험, 판매자 문의 통계를 바탕으로 작성했다.
> 다른 팀원이나 에이전트가 이 문서만 보고 구현할 수 있도록 결정 사항과 그 이유를 함께 적는다.

## 0. 한눈에 보기

- **문제**: 주문 검색이 느리다. 지금은 `ILIKE`로 `orders`와 `order_items`를 조인하며 응답 시간이 p95 2.8초, p99 9.4초다.
- **방식**: 별도 검색 엔진 없이 PostgreSQL의 `pg_trgm` 확장과 GIN 인덱스를 쓴다. 검색 전용 테이블 `order_search_docs`를 만들고, 아웃박스(`search_outbox`) + 워커(`search-indexer`)로 동기화한다.
- **API**: 새 엔드포인트 없이 기존 `GET /api/v1/orders`에 `q` 파라미터를 추가한다.
- **목표**: 검색 응답 p95 300ms 이하, 주문 변경 후 검색 반영 5초 이내(p95).
- **스테이징 결과**: p95 2.8초 → 180ms, p99 9.4초 → 410ms.
- **출시**: 기능 플래그 `ORDER_SEARCH_V2_ENABLED`로 5% → 25% → 100%, 단계마다 이틀씩 관찰. 되돌릴 때는 플래그만 끈다.
- **담당/기한**: 백엔드 양시우 님 2026-12-30, 프론트 구하은 님 2027-01-05.
- **막힌 것**: 운영 DB `pg_trgm` 설치 권한(DBA 답 없음), 검색어 로그 저장 여부(법무 노은채 님이 2026-12-12까지 답).

## 1. 배경

### 1.1 요구사항이 정해진 과정

사용자와 요구사항을 두 번 주고받았다. 처음 요청은 '주문 검색이 느리니 고쳐 달라'였고, 두 번째에서 아래 1차 범위(2장)로 좁혔다.

### 1.2 근거 데이터

| 항목 | 값 | 출처 |
|---|---|---|
| 현재 검색 응답 시간 | p95 2.8초, p99 9.4초 | 느린 쿼리 로그 / 측정 |
| 최근 2주 느린 쿼리 상위 20개 중 주문 검색 | 13개 | 느린 쿼리 로그 |
| '검색이 느리다' 판매자 문의 | 월 평균 140건 | 판매자 문의 통계 |
| 검색어 길이 3글자 이상 비율 | 91% | 검색 통계 |
| 검색 유형 비율 | 주문번호 44%, 구매자명 29%, 상품명 21%, 연락처 6% | 검색 통계 |
| `OrderRepository.search()` 길이 | 96줄 | 코드 |
| 현재 검색 관련 테스트 수 | 4개 | 코드 |

현재 구현은 `ILIKE '%...%'`로 `orders`와 `order_items`를 조인하므로 인덱스를 타지 못하고, 상품명이 여러 개인 주문은 조인 결과가 불어난다. 이 때문에 응답 꼬리(p99)가 특히 길다.

## 2. 범위

### 2.1 1차 범위 (이번 작업)

- 주문번호 검색
- 구매자명 검색
- 연락처 뒷자리 검색 (뒷 4자리 정확히 일치)
- 상품명 검색 (부분 일치)

### 2.2 2차로 미룬 것

- 주문 메모 검색
- 저장된 검색

### 2.3 1차에서 지원하지 않는 것

- **한글 초성 검색**: 초성 인덱스를 추가하면 인덱스 크기가 약 2배가 된다. 디스크 여유(8장)와 일정을 고려해 뺐다.
- **유사도 정렬**: 인터뷰한 판매자 5명 중 5명이 최신 주문부터 보길 원했다. 결과는 주문일시 내림차순으로만 정렬한다.

### 2.4 나중에 생각할 것

- 초성 검색
- 오타 교정
- 검색어 자동 완성

## 3. 용어

| 용어 | 뜻 |
|---|---|
| trigram | 문자열을 세 글자씩 자른 조각. 예: `이어폰` → `이어폰` 한 조각, `bluetooth` → `blu`, `lue`, `uet`, … |
| GIN 인덱스 | 값에서 행을 찾는 역색인 구조. trigram 조각 → 그 조각을 가진 행 목록을 저장한다. |
| 아웃박스 패턴 | 변경 내용을 같은 DB의 표에 먼저 적어 두고 별도 프로세스가 읽어 가는 방식. |
| 백필 | 이 문서에서 '백필'은 기존 데이터를 새 구조에 채워 넣는 작업을 뜻한다. |
| 반영 지연 | 주문이 바뀐 시점부터 그 변경이 검색 결과에 보이기까지 걸리는 시간. |

## 4. 대안 비교와 결정

### 4.1 검색 방식

| 대안 | 내용 | 결론 | 이유 |
|---|---|---|---|
| 대안 1 | Elasticsearch 도입 | 제외 | 클러스터 운영 부담이 있고 월 약 210만 원이 든다. |
| 대안 2 | PostgreSQL 전문 검색(`tsvector`) | 제외 | 한국어 형태소 분석기가 없어 부분 일치가 약하다. |
| 대안 3 | `orders` 테이블에 GIN 인덱스를 직접 건다 | 제외 | 주문 저장이 18% 느려진다. |
| **채택** | `pg_trgm` + GIN 인덱스, 검색 전용 테이블 | 채택 | 별도 검색 엔진 없이 부분 일치를 인덱스로 처리할 수 있고, 주문 저장 경로와 분리된다. |

### 4.2 GIN과 GiST

`gin_trgm_ops`와 `gist_trgm_ops`를 비교했다. GIN이 조회는 3배 빠르고 갱신은 느리다. 검색 테이블은 워커가 비동기로 갱신하므로 갱신 속도보다 조회 속도가 중요하다. 따라서 **`gin_trgm_ops`를 쓴다**.

### 4.3 데이터 구조: 컬럼 추가 대신 별도 테이블

초안에서는 `orders`에 `search_text` 컬럼을 추가하려 했다. 상품명이 여러 개라(`order_items`가 1:N) 한 컬럼에 담기 어렵고 주문 테이블을 건드리게 되어 **별도 테이블 `order_search_docs`로 바꿨다**. 주문 하나에 한 행이고 검색할 필드를 모아 둔다.

### 4.4 동기화 방식

| 방식 | 결론 | 이유 |
|---|---|---|
| DB 트리거 | 제외 | 배포 관리가 어렵다. |
| 애플리케이션 이중 쓰기 | 제외 | 불일치 위험이 있다. |
| 초안: 워커 없이 주문 저장 때 바로 갱신 | 제외 | 주문 저장이 40ms 느려졌다. |
| **아웃박스 + 워커** | 채택 | 주문 변경과 같은 트랜잭션에서 기록하므로 유실이 없고, 무거운 갱신은 워커가 한다. |

### 4.5 워커 간격 2초

1초면 DB 부하가 4% 늘고, 더 길게 잡으면 반영 지연 목표(5초, p95)를 못 맞춘다. 그래서 2초(`SEARCH_INDEXER_INTERVAL_MS=2000`)로 정했다.

## 5. 목표와 완료 기준

| 지표 | 현재 | 목표 |
|---|---|---|
| 검색 응답 시간 p95 | 2.8초 | 300ms 이하 |
| 반영 지연 p95 | (없음) | 5초 이내 |

**완료 기준**: 부하 테스트(`k6/order-search.js`, 초당 50회 검색, 10분)에서 검색 응답 p95가 300ms 이하이고 반영 지연 p95가 5초 이하다.

스테이징 실험 결과(검색어 표본 500개로 세 번 실행): p95가 2.8초에서 180ms로, p99가 9.4초에서 410ms로 줄었다. 목표 대비 여유가 있다.

## 6. 상세 설계

### 6.1 전체 흐름

```
[OrderWriteService] --(같은 트랜잭션)--> orders / order_items
                     \-----------------> search_outbox (order_id, op)

[search-indexer] (2초 간격)
   search_outbox 미처리 행 읽기
   -> 주문 다시 읽어 normalizeSearchText()
   -> order_search_docs upsert (삭제면 delete)
   -> processed_at 기록 / 실패 시 attempts 증가, 5번이면 dead + 알람

[search-outbox-cleaner] 반영 끝난 행을 40분 뒤 삭제
[verify-order-search]   매일 03:30, 주문 1,000건 표본 비교

GET /api/v1/orders?q=...
   ORDER_SEARCH_V2_ENABLED=on  -> order_search_docs (pg_trgm + GIN)
   ORDER_SEARCH_V2_ENABLED=off -> 기존 ILIKE 검색
```

### 6.2 테이블: `order_search_docs`

마이그레이션 파일: `migrations/20261222_create_order_search_docs.ts`

| 컬럼 | 설명 |
|---|---|
| `order_id` | 주문 ID. PK (upsert의 충돌 키) |
| `seller_id` | 판매자 ID. 모든 검색의 필수 조건 |
| `order_no` | 주문번호 |
| `buyer_name_norm` | 정규화된 구매자명 (PII) |
| `phone_last4` | 연락처 뒷 4자리 (PII) |
| `product_names_norm` | 주문의 모든 상품명을 정규화해 이어 붙인 값 |
| `ordered_at` | 주문일시. 정렬·기간 조건에 사용 |
| `updated_at` | 검색 문서 갱신 시각 |

DDL 스케치 (타입은 기존 `orders` 컬럼 타입에 맞춘다):

```sql
CREATE TABLE order_search_docs (
  order_id           bigint PRIMARY KEY,
  seller_id          bigint      NOT NULL,
  order_no           text        NOT NULL,
  buyer_name_norm    text,
  phone_last4        char(4),
  product_names_norm text,
  ordered_at         timestamptz NOT NULL,
  updated_at         timestamptz NOT NULL DEFAULT now()
);
```

인덱스는 **백필이 끝난 뒤에** 만든다(먼저 만들면 백필이 3배 느려진다, 9장). 따라서 마이그레이션은 테이블과 PK만 만들고, trigram 인덱스는 백필 후 별도 단계에서 만든다.

```sql
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX idx_osd_product_trgm ON order_search_docs USING gin (product_names_norm gin_trgm_ops);
-- 구매자명도 같은 방식 (스테이징 측정 크기 2.3GB)
CREATE INDEX idx_osd_buyer_trgm ON order_search_docs USING gin (buyer_name_norm gin_trgm_ops);
```

제안(스테이징 측정 전): 주문번호와 연락처 뒷자리, 정렬은 `seller_id`를 앞에 둔 B-tree 복합 인덱스로 처리한다. 예: `(seller_id, ordered_at DESC)`, `(seller_id, phone_last4)`, `(seller_id, order_no)`. 주문번호를 부분 일치로 검색해야 한다면 `order_no`에도 trigram GIN을 건다. 크기는 스테이징에서 다시 재고 8장 수치와 비교한다.

인덱스 생성 시간을 줄이려고 `work_mem`을 64MB로 올려 봤다. 운영에서 인덱스를 만들 때도 같은 설정을 세션 단위로 적용하는 것을 검토한다.

### 6.3 테이블: `search_outbox`

| 컬럼 | 설명 |
|---|---|
| `id` | PK |
| `order_id` | 변경된 주문 |
| `op` | 변경 종류 (예: `upsert`, `delete`) |
| `created_at` | 기록 시각. 반영 지연 계산의 시작점 |
| `processed_at` | 반영 완료 시각. NULL이면 미처리 |
| `attempts` | 실패 횟수. 5번이면 `dead`로 표시 |

`dead` 표시는 별도 컬럼 없이 `attempts`가 5에 도달한 행으로 판단하거나, 구현 시 상태 값을 둔다. 어느 쪽이든 워커는 `dead` 행을 다시 집지 않는다.

### 6.4 정규화: `normalizeSearchText()`

- 소문자로 바꾼다.
- 공백을 없앤다.
- 전화번호는 숫자만 남긴다.
- 예: `Blue Tooth 이어폰` → `bluetooth이어폰`

검색어(`q`)에도 **같은 함수**를 적용해야 저장값과 맞는다.

```ts
// src/orders/search/normalize-search-text.ts
export function normalizeSearchText(input: string): string {
  return input.toLowerCase().replace(/\s+/g, '');
}

export function normalizePhoneDigits(input: string): string {
  return input.replace(/\D/g, '');
}

// 'Blue Tooth 이어폰' -> 'bluetooth이어폰'
```

### 6.5 동기화

1. **아웃박스 기록**: 주문이 바뀌면 `search_outbox`에 기록한다. 주문 변경과 **같은 트랜잭션 안에서** 한다. `OrderWriteService`의 저장 지점 세 곳에 넣는다.
2. **워커 `search-indexer`**: 2초 간격으로 아웃박스를 읽어 `order_search_docs`에 반영한다. 실행: `npm run start:search-indexer`.
3. **upsert**: `ON CONFLICT (order_id) DO UPDATE`.
4. **삭제**: 삭제된 주문은 검색 문서도 지운다.
5. **실패 처리**: 한 행을 5번 실패하면 `dead`로 표시하고 알람을 보낸다.
6. **정리**: 반영이 끝난 아웃박스 행은 배치 `search-outbox-cleaner`가 40분 뒤에 지운다.

```ts
// OrderWriteService 저장 지점 (세 곳 공통)
await this.db.transaction(async (tx) => {
  await tx.orders.save(order);
  await tx.searchOutbox.insert({ order_id: order.id, op: 'upsert' }); // 삭제면 'delete'
});
```

```ts
// search-indexer 한 주기
async function tick() {
  const rows = await db.query(`
    SELECT id, order_id, op FROM search_outbox
    WHERE processed_at IS NULL AND attempts < 5
    ORDER BY id
    LIMIT 500
    FOR UPDATE SKIP LOCKED`);
  for (const row of rows) {
    try {
      if (row.op === 'delete') {
        await db.query('DELETE FROM order_search_docs WHERE order_id = $1', [row.order_id]);
      } else {
        const doc = await buildSearchDoc(row.order_id); // normalizeSearchText() 적용
        if (!doc) {
          await db.query('DELETE FROM order_search_docs WHERE order_id = $1', [row.order_id]);
        } else {
          await db.query(`
            INSERT INTO order_search_docs (order_id, seller_id, order_no, buyer_name_norm,
              phone_last4, product_names_norm, ordered_at, updated_at)
            VALUES ($1,$2,$3,$4,$5,$6,$7, now())
            ON CONFLICT (order_id) DO UPDATE SET
              seller_id = EXCLUDED.seller_id, order_no = EXCLUDED.order_no,
              buyer_name_norm = EXCLUDED.buyer_name_norm, phone_last4 = EXCLUDED.phone_last4,
              product_names_norm = EXCLUDED.product_names_norm,
              ordered_at = EXCLUDED.ordered_at, updated_at = now()`, doc.values);
        }
      }
      await markProcessed(row.id);               // processed_at = now()
      metrics.searchIndexLagSeconds.observe(lagSeconds(row));
    } catch (e) {
      const attempts = await incrementAttempts(row.id);
      if (attempts >= 5) { await markDead(row.id); alert('search_outbox dead', row); }
    }
  }
}
setInterval(tick, Number(process.env.SEARCH_INDEXER_INTERVAL_MS ?? 2000));
```

같은 주문에 대한 아웃박스 행이 여러 개여도 워커가 매번 주문을 다시 읽어 최신 상태로 upsert하므로 순서 문제가 생기지 않는다.

### 6.6 API

새 엔드포인트는 만들지 않는다. 기존 `GET /api/v1/orders`에 `q` 파라미터를 추가한다. 기존 목록 화면·클라이언트와 커서·필터 규칙을 그대로 공유하기 위해서다.

요청 예시:

```
GET /api/v1/orders?q=블루투스&from=2026-06-01&cursor=eyJvIjoxMjN9
```

규칙:

| 항목 | 규칙 | 이유 |
|---|---|---|
| 검색어 길이 | 최소 3글자(`SEARCH_MIN_QUERY_LENGTH=3`). 더 짧으면 `422` + `QUERY_TOO_SHORT` | trigram 인덱스는 3글자 미만에서 쓸 수 없다. 검색어의 91%가 이미 3글자 이상이다. |
| 연락처 | 뒷 4자리가 정확히 일치하는 것만 | 전체 번호를 인덱싱하면 개인정보 위험이 커진다. |
| 권한 | 구매자명·연락처 검색에는 `orders:search_pii` 필요. 없으면 주문번호와 상품명만 검색 | PII 보호 |
| 정렬 | 주문일시 내림차순만. 유사도 정렬 없음 | 인터뷰한 판매자 5명 중 5명이 최신 주문부터 보길 원했다. |
| 페이지 | 커서 기반, 한 번에 50건 | 기존 목록 화면과 같은 값이다. |
| 기간 | 기본 최근 1년, 최대 5년. 넘으면 `422` + `SEARCH_RANGE_TOO_LARGE` | 검색 범위 제한 |

오류 코드:

| 코드 | HTTP | 조건 |
|---|---|---|
| `QUERY_TOO_SHORT` | 422 | 정규화 후 검색어가 3글자 미만 |
| `SEARCH_RANGE_TOO_LARGE` | 422 | 검색 기간이 3년 초과 |

참고: 3글자 기준은 정규화(공백 제거) **후** 길이로 판단한다. 예를 들어 `a b`는 정규화하면 `ab`이므로 `QUERY_TOO_SHORT`다. 연락처 검색어는 숫자만 남긴 뒤 정확히 4자리일 때만 연락처 조건에 쓴다.

### 6.7 검색 SQL

기본 형태(상품명):

```sql
SELECT order_id FROM order_search_docs WHERE seller_id = $1 AND product_names_norm LIKE '%' || $2 || '%' ORDER BY ordered_at DESC LIMIT 50;
```

전체 조건 스케치 (권한과 커서 포함):

```sql
SELECT order_id, ordered_at
FROM order_search_docs
WHERE seller_id = $1
  AND ordered_at >= $from AND ordered_at < $to
  AND (
        order_no = $q_raw                                   -- 주문번호
     OR product_names_norm LIKE '%' || $q || '%'            -- 상품명
     -- 아래 두 줄은 orders:search_pii 권한이 있을 때만 붙인다
     OR buyer_name_norm LIKE '%' || $q || '%'               -- 구매자명
     OR phone_last4 = $q_digits                             -- 연락처 뒷 4자리
  )
  AND (ordered_at, order_id) < ($cursor_ordered_at, $cursor_order_id)  -- 커서
ORDER BY ordered_at DESC, order_id DESC
LIMIT 50;
```

- `$q`에 들어가는 값은 `%`, `_`를 이스케이프한다.
- 찾은 `order_id`로 기존 목록 응답과 같은 형태의 주문 데이터를 조회해 돌려준다.
- `OR` 조건이 플랜을 망치면 필드별 쿼리를 `UNION`으로 나눈 뒤 정렬한다. `EXPLAIN ANALYZE`로 확인한다.

### 6.8 기존 코드 수정

- `OrderRepository.search()`(현재 96줄)를 플래그에 따라 나눈다.
  - `ORDER_SEARCH_V2_ENABLED`가 꺼져 있으면 기존 `ILIKE` 검색을 그대로 쓴다.
  - 켜져 있으면 새 검색(`order_search_docs`)을 쓴다.
- `OrderWriteService`의 저장 지점 세 곳에 아웃박스 기록을 넣는다.

```ts
// OrderRepository
async search(params: OrderSearchParams) {
  return this.flags.isEnabled('ORDER_SEARCH_V2_ENABLED', params.sellerId)
    ? this.searchV2(params)      // order_search_docs
    : this.searchLegacy(params); // 기존 ILIKE 코드를 그대로 옮김
}
```

출시가 트래픽 5% 단위로 나뉘므로 플래그는 판매자(또는 요청) 단위로 비율을 나눌 수 있어야 한다.

### 6.9 프론트엔드

- 주문 목록 화면의 검색창을 `OrderSearchBar`로 바꾼다.
- 입력은 250ms 디바운스한다.
- 훅 `useOrderSearch`를 추가한다. `q`, 기간, 커서를 관리하고 `GET /api/v1/orders`를 호출한다.
- 3글자 미만이면 요청하지 않고 안내 문구를 보여 준다(서버도 `QUERY_TOO_SHORT`로 막는다).
- `orders:search_pii` 권한이 없으면 안내 문구에 '주문번호와 상품명으로 검색'을 표시한다.

```tsx
function useOrderSearch(initial: { from?: string }) {
  const [q, setQ] = useState('');
  const debounced = useDebounce(q, 250);
  const enabled = debounced.replace(/\s+/g, '').length >= 3;
  return useInfiniteQuery({
    queryKey: ['orders', 'search', debounced, initial.from],
    enabled,
    queryFn: ({ pageParam }) =>
      api.get('/api/v1/orders', { params: { q: debounced, from: initial.from, cursor: pageParam } }),
    getNextPageParam: (last) => last.nextCursor,
  });
}
```

## 7. 보안과 개인정보

- **경고**: `order_search_docs`에는 구매자명과 연락처 뒷자리가 평문으로 들어간다.
  - DB 접근 권한을 `orders`와 같게 제한한다.
  - 백업 암호화 대상에 넣는다.
- 연락처는 뒷 4자리만 저장·검색한다. 전체 번호를 인덱싱하면 개인정보 위험이 커진다.
- 구매자명·연락처 검색은 `orders:search_pii` 권한이 있을 때만 한다.
- **미해결**: 판매자가 입력한 검색어를 로그로 저장할지 정해지지 않았다. 검색어에 개인정보가 들어갈 수 있다. 법무 담당 노은채 님이 2026-12-12까지 답한다. 답이 오기 전까지는 검색어 원문을 애플리케이션 로그·메트릭 라벨에 남기지 않는다(길이·유형 등만 기록).

## 8. 용량

- 테이블과 인덱스로 약 14GB가 더 필요하다. 지금 여유는 60GB다.
- 스테이징에서 잰 인덱스 크기: 상품명 GIN 9.1GB, 구매자명 GIN 2.3GB.
- 초성 인덱스를 넣지 않는 이유 중 하나가 이 용량이다(넣으면 인덱스 크기가 약 2배).

## 9. 초기 적재(백필)와 마이그레이션

| 항목 | 값 |
|---|---|
| 스크립트 | `scripts/backfill-order-search.ts` |
| 명령 | `npm run script:backfill-order-search -- --from 2021-01-01 --batch 10000` |
| 배치 크기 | 10,000행 (`SEARCH_BACKFILL_BATCH=10000`) |
| 실행 시간대 | 트래픽이 적은 01:00에서 05:00 사이 |
| 예상 소요 | 운영 약 3시간 (스테이징 2시간 10분) |

순서:

1. 운영 DB에 `CREATE EXTENSION IF NOT EXISTS pg_trgm;` (DBA 권한 필요, 11장 리스크). 스테이징의 `pg_trgm` 버전은 1.6이며 운영 버전도 확인한다.
2. `migrations/20261222_create_order_search_docs.ts` 적용: `order_search_docs`, `search_outbox` 생성 (trigram 인덱스 제외).
3. 아웃박스 기록 코드 배포(플래그 꺼진 상태). 이 시점부터 바뀌는 주문은 아웃박스에 쌓인다.
4. `search-indexer` 기동(`npm run start:search-indexer`).
5. 백필 실행 (01:00~05:00). 백필은 upsert이므로 워커와 겹쳐도 최종 상태는 같다.
6. 백필이 끝난 뒤 GIN 인덱스 생성. 먼저 만들면 백필이 3배 느려진다.
7. `scripts/verify-order-search.ts`를 한 번 수동 실행해 불일치율 확인.
8. 플래그 단계 출시(12장).

백필 스크립트 스케치:

```ts
// scripts/backfill-order-search.ts
// --from 2021-01-01 --batch 10000
let lastId = 0;
for (;;) {
  const orders = await loadOrders({ from: args.from, afterId: lastId, limit: args.batch });
  if (orders.length === 0) break;
  await upsertSearchDocs(orders.map(buildSearchDocFromOrder)); // normalizeSearchText() 적용
  lastId = orders[orders.length - 1].id;
  log(`backfilled up to order_id=${lastId}`);                 // 중단 시 재개 지점
}
```

중단되면 마지막 `order_id`부터 다시 시작할 수 있게 한다. 05:00까지 끝나지 않으면 멈추고 다음 날 이어서 한다.

## 10. 운영

### 10.1 환경 변수

| 이름 | 값 |
|---|---|
| `SEARCH_INDEXER_INTERVAL_MS` | `2000` |
| `SEARCH_BACKFILL_BATCH` | `10000` |
| `SEARCH_MIN_QUERY_LENGTH` | `3` |
| `ORDER_SEARCH_V2_ENABLED` | 기능 플래그 |

### 10.2 메트릭과 알람

- `order_search_latency_ms`: 검색 응답 시간.
- `search_index_lag_seconds`: 반영 지연(`processed_at - created_at`).
- 반영 지연이 90초를 넘으면 알람을 보낸다.
- 아웃박스 행이 `dead`가 되면 알람을 보낸다.
- 일관성 점검 불일치가 0.1%를 넘으면 알람을 보낸다.
- 대시보드는 Grafana `shopdesk / order-search`에 만든다.

### 10.3 일관성 점검

매일 03:30에 `scripts/verify-order-search.ts`가 주문 1,000건을 뽑아 `orders`/`order_items`에서 만든 기대 문서와 `order_search_docs`를 비교한다. 불일치가 0.1%를 넘으면 알람을 보낸다. 점검 직전 5초 안에 바뀐 주문은 반영 중일 수 있으므로 제외한다.

### 10.4 배치

- `search-outbox-cleaner`: 반영이 끝난 아웃박스 행을 40분 뒤에 지운다.

## 11. 테스트

현재 검색 관련 테스트는 4개뿐이다. 아래를 추가한다.

### 11.1 단위 테스트 (`src/orders/search/order-search.service.spec.ts`)

| 케이스 | 기대 |
|---|---|
| `normalizeSearchText('Blue Tooth 이어폰')` | `bluetooth이어폰` |
| 전화번호 정규화 `010-1234-5678` | 숫자만 남김 |
| 검색어 2글자 | `422`, `QUERY_TOO_SHORT` |
| 공백 포함 `a b` | 정규화 후 2글자 → `QUERY_TOO_SHORT` |
| 기간 5년 초과 | `422`, `SEARCH_RANGE_TOO_LARGE` |
| 기간 미지정 | 최근 1년 적용 |
| `orders:search_pii` 없음 | 구매자명·연락처 조건이 쿼리에 붙지 않음 |
| 연락처 4자리 | `phone_last4` 정확히 일치 조건만 |
| 플래그 꺼짐 | 기존 `ILIKE` 경로 호출 |
| 정렬·페이지 | `ordered_at` 내림차순, 50건, 다음 커서 |
| `%`, `_` 포함 검색어 | 이스케이프됨 |

### 11.2 E2E (`test/e2e/order-search.e2e-spec.ts`) — 시나리오 6개

1. 주문번호 검색
2. 상품명 부분 일치
3. PII 권한 없음 (구매자명으로 검색해도 결과에 걸리지 않음)
4. 짧은 검색어 (`QUERY_TOO_SHORT`)
5. 변경 후 반영 (상품명 변경 → 5초 안에 새 이름으로 검색됨)
6. 삭제된 주문 (삭제 후 검색 결과에서 빠짐)

### 11.3 부하 테스트 (`k6/order-search.js`)

- 초당 50회 검색을 10분 동안 돌린다.
- 통과 조건: 검색 응답 p95 300ms 이하, 반영 지연 p95 5초 이하.
- 검색어는 실제 유형 비율(주문번호 44%, 구매자명 29%, 상품명 21%, 연락처 6%)에 맞춰 섞는다.

## 12. 출시와 롤백

- 기능 플래그 `ORDER_SEARCH_V2_ENABLED`로 켜고 끈다. 꺼져 있으면 기존 `ILIKE` 검색을 쓴다.
- 출시 순서: 트래픽의 5% → 25% → 100%, 단계마다 이틀씩 본다.
- 단계별로 확인할 것: `order_search_latency_ms` p95, `search_index_lag_seconds`, `dead` 행 수, 일관성 점검 결과, 판매자 문의.
- **롤백**: 플래그만 끈다. 테이블과 워커는 그대로 둬도 된다(아웃박스 동기화는 계속되므로 다시 켤 때 백필이 필요 없다).

## 13. 작업 분해와 일정

일정: 백엔드 8일, 프론트 2일, 백필 1일.

| # | 작업 | 담당 | 산출물 |
|---|---|---|---|
| B1 | `pg_trgm` 설치 권한 확보 (DBA) | 양시우 | 운영 DB 확장 설치 |
| B2 | 마이그레이션 (`order_search_docs`, `search_outbox`) | 양시우 | `migrations/20261222_create_order_search_docs.ts` |
| B3 | `normalizeSearchText()` + 단위 테스트 | 양시우 | |
| B4 | `OrderWriteService` 저장 지점 세 곳에 아웃박스 기록 | 양시우 | |
| B5 | `search-indexer` 워커 (upsert, 삭제, 재시도 5회, `dead` 알람) | 양시우 | `npm run start:search-indexer` |
| B6 | `search-outbox-cleaner` 배치 | 양시우 | |
| B7 | `OrderRepository.search()` 플래그 분기, `q` 파라미터, 권한·오류 코드 | 양시우 | |
| B8 | 메트릭·알람·Grafana `shopdesk / order-search` | 양시우 | |
| B9 | `scripts/verify-order-search.ts` | 양시우 | |
| B10 | E2E 6개, k6 부하 테스트 | 양시우 | |
| D1 | 백필 스크립트 + 운영 백필 + 인덱스 생성 (1일) | 양시우 | `scripts/backfill-order-search.ts` |
| F1 | `OrderSearchBar`, `useOrderSearch`, 250ms 디바운스 (2일) | 구하은 | |
| R1 | 5% → 25% → 100% 출시 | 양시우 | |

기한:

- 백엔드: 양시우 님, 2026-12-30까지.
- 프론트: 구하은 님, 2027-01-05까지.

## 14. 리스크

| 리스크 | 영향 | 대응 |
|---|---|---|
| **운영 DB `pg_trgm` 설치 권한 미확보**: DBA에게 요청했지만 아직 답을 받지 못했다. 12월 3일 미팅도 연기됐다. | 안 되면 일정이 밀린다. | 미팅 일정을 다시 잡고 B1을 최우선으로 처리. 스테이징 버전 1.6과 운영 버전 호환성 자료를 함께 전달. |
| 검색 문서에 PII 평문 저장 | 유출 시 개인정보 사고 | 접근 권한을 `orders`와 동일하게, 백업 암호화 대상 포함 |
| 검색어 로그 저장 여부 미정 | 로그에 PII 기록 가능 | 2026-12-12 법무 답변 전까지 검색어 원문 미기록 |
| 디스크 (약 14GB 추가, 여유 60GB) | 여유 감소 | 인덱스 생성 전 여유 공간 재확인 |
| 백필이 01:00~05:00 안에 끝나지 않음 (운영 약 3시간 예상) | 트래픽 시간대 부하 | 재개 가능한 백필, 05:00에 중단 후 다음 날 이어서 |
| 동기화 누락·불일치 | 검색 결과 누락 | 매일 03:30 일관성 점검, 0.1% 초과 알람, `dead` 알람, 반영 지연 90초 알람 |
| GIN 갱신이 느림 | 워커 처리 지연 | 워커가 비동기로 갱신하므로 주문 저장에는 영향 없음. `search_index_lag_seconds` 감시 |
| 검색 결과가 기존과 다름 (3글자 제한, 연락처 4자리 정확 일치 등) | 판매자 혼란 | 프론트 안내 문구, 단계 출시 중 문의 모니터링 |

## 15. 미해결 질문

| 질문 | 담당 | 기한 |
|---|---|---|
| 판매자가 입력한 검색어를 로그로 저장할지 (검색어에 개인정보가 들어갈 수 있음) | 법무 노은채 님 | 2026-12-12 |
| 운영 DB `pg_trgm` 설치 권한 | DBA | 미정 (12월 3일 미팅 연기) |

## 16. 범위 밖 발견 (이번 작업에서 다루지 않음)

- `orders` 테이블에 쓰이지 않는 인덱스 `idx_orders_memo`가 있다.
- 주문 목록 API가 전체 건수를 매번 다시 센다.

두 가지 모두 별도 과제로 남긴다.
