# query-guard Specification

## Purpose

AI가 만든 SQL을 실행 전에 검사해, 허용되지 않은 연산·테이블과 큰 스캔을 막고, 고치는 방법을 힌트로 알려 줍니다.

## Requirements

### Requirement: 파싱과 단일 문장
검사기는 엔진 문법(Trino, Oracle)으로 SQL을 파싱해야 하고(MUST), 파싱에 실패하거나 문장이 둘 이상이면 거부해야 한다(MUST).

#### Scenario: 여러 문장
- **WHEN** `SELECT 1; DELETE FROM t`를 검사한다
- **THEN** `GW_MULTI_STATEMENT`로 거부한다

#### Scenario: 문법 오류
- **WHEN** 파싱할 수 없는 SQL을 검사한다
- **THEN** `GW_SQL_PARSE_ERROR`(재시도 가능)로 거부한다

### Requirement: 금지 문장
검사기는 세션·엔진 제어 문장과 실행을 동반하는 계획 조회를 거부해야 한다(MUST). 대상은 `SET SESSION`, `CALL`, `EXPLAIN ANALYZE`, `GRANT`, `ALTER SYSTEM` 등이다.

#### Scenario: 세션 설정 변경
- **WHEN** `SET SESSION hive.query_partition_filter_required = false`를 검사한다
- **THEN** `GW_STATEMENT_FORBIDDEN`(재시도 불가)으로 거부한다

### Requirement: 등록된 테이블만 허용
검사기는 SQL이 참조하는 모든 테이블(서브쿼리, CTE, JOIN 포함)이 역할에 등록된 테이블인지 확인해야 한다(MUST). CTE 이름은 테이블로 보지 않아야 한다(MUST).

#### Scenario: 서브쿼리 안의 미등록 테이블
- **WHEN** 서브쿼리에서 등록되지 않은 테이블을 읽는다
- **THEN** `GW_TABLE_NOT_ALLOWED`로 거부하고 그 테이블 이름을 알려 준다

### Requirement: 파티션 조건
파티션 테이블을 읽는 SQL은 파티션 컬럼에 대한 조건이 있어야 하고(MUST), 그 조건은 위아래가 닫힌 범위여야 하며(MUST), 범위는 테이블의 최대 기간(기본 31일)을 넘지 않아야 한다(MUST).

#### Scenario: 파티션 조건 없음
- **WHEN** `SELECT c FROM t`를 검사하고 t의 파티션 컬럼이 `dt`다
- **THEN** `GW_PARTITION_MISSING`(재시도 가능)으로 거부하고, `dt` 조건 예시를 힌트로 준다

#### Scenario: 열린 범위
- **WHEN** `WHERE dt > '2000-01-01'`처럼 한쪽만 막힌 조건을 검사한다
- **THEN** `GW_PARTITION_UNBOUNDED`(재시도 가능)로 거부한다

#### Scenario: 너무 긴 기간
- **WHEN** 최대 31일인 테이블에 92일 범위를 검사한다
- **THEN** `GW_PARTITION_RANGE_TOO_WIDE`(재시도 가능)로 거부하고, 최대 기간을 알려 준다

#### Scenario: 허용 범위
- **WHEN** `WHERE dt = '2026-12-23'` 또는 `dt BETWEEN '2026-12-01' AND '2026-12-23'`을 검사한다
- **THEN** 파티션 검사를 통과한다

### Requirement: 컬럼 명시
검사기는 `SELECT *`가 금지된 테이블에서 `*`를 쓰면 거부해야 한다(MUST).

#### Scenario: SELECT *
- **WHEN** `SELECT * FROM t WHERE dt = '2026-12-23'`을 검사하고 t는 `SELECT *` 금지다
- **THEN** `GW_SELECT_STAR`(재시도 가능)로 거부하고, 컬럼 목록을 힌트로 준다

### Requirement: 행 수 제한
검사기는 SELECT 문에 LIMIT이 없거나 역할의 행 수 상한보다 크면 상한으로 줄인 SQL을 만들어야 한다(MUST).

#### Scenario: LIMIT 없음
- **WHEN** 상한이 1,000인 역할의 SQL에 LIMIT이 없다
- **THEN** 실행할 SQL에 LIMIT 1,000이 붙고, 검사 메모에 그 사실이 남는다
