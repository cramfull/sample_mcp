# query-execution Specification

## Purpose

검사를 통과한 쿼리를 뒷단으로 실행하고, 결과 크기·페이지·오류 형식·재시도 한도를 일정하게 지켜 에이전트가 고쳐서 다시 시도할 수 있게 합니다.

## Requirements

### Requirement: 테이블 확인 선행 조건
`run_query`와 `validate_query`는 SQL이 참조하는 모든 테이블이 같은 대화에서 TTL 안에 `describe_table`로 확인된 경우에만 진행해야 한다(MUST).

#### Scenario: 설명하지 않은 테이블
- **WHEN** 같은 대화에서 `describe_table`을 거치지 않은 테이블로 `run_query`를 호출한다
- **THEN** `GW_CONTEXT_REQUIRED`(재시도 가능)로 거부하고, 확인할 테이블 이름을 힌트로 준다

### Requirement: 실행 전 검사
`run_query`는 항상 쿼리 검사를 거친 SQL만 실행해야 한다(MUST). 검사를 건너뛰는 인자는 없어야 한다(MUST).

#### Scenario: 검사 실패
- **WHEN** 검사에서 거부된 SQL로 `run_query`를 호출한다
- **THEN** 뒷단을 호출하지 않고 검사 오류를 돌려준다

### Requirement: 재시도 한도
게이트웨이는 사용자와 대화 단위로 실패한 `run_query` 횟수를 세야 하고(MUST), 한도(기본 3회)에 이르면 이후 호출을 `GW_RETRY_EXHAUSTED`(재시도 불가)로 거부해야 한다(MUST). 성공하면 횟수를 초기화해야 한다(MUST).

#### Scenario: 한도 초과
- **WHEN** 같은 대화에서 `run_query`가 3번 실패한 뒤 4번째로 호출된다
- **THEN** `GW_RETRY_EXHAUSTED`로 거부하고, 사용자에게 실패 이유를 설명하라고 안내한다

#### Scenario: 실패 응답의 차수 표시
- **WHEN** 두 번째 실패가 일어난다
- **THEN** 오류에 `attempt: 2`, `max_attempts: 3`이 들어 있다

### Requirement: 오류 형식
모든 실패는 `ok=false`, `error_code`, `source`, `message`, `hint`, `retryable`, `attempt`, `max_attempts`, 그리고 있으면 `db_error`를 담은 구조로 돌려줘야 한다(MUST). 스택 트레이스와 비밀값은 담지 않아야 한다(MUST).

#### Scenario: DB 오류 변환
- **WHEN** 뒷단이 Trino의 파티션 필터 필수 오류나 `ORA-01031`·`ORA-41900`을 돌려준다
- **THEN** 각각 `GW_PARTITION_MISSING`, `GW_DB_PERMISSION_DENIED`로 바꾸고 원문은 `db_error`에 둔다

### Requirement: 결과 크기와 페이지
`run_query`는 LLM에게 한 번에 최대 페이지 크기(기본 100행)만 돌려줘야 하고(MUST), 전체 행 수와 다음 페이지 커서를 알려야 한다(MUST). 커서는 사용자·대화·쿼리에 묶여 서명되고 만료되어야 하며(MUST), 위조되거나 다른 사용자의 커서는 거부해야 한다(MUST).

#### Scenario: 결과가 페이지보다 많음
- **WHEN** 결과가 250행이다
- **THEN** 100행과 "250행 중 1~100행" 안내, `next_page` 커서를 돌려준다

#### Scenario: 다른 사용자의 커서
- **WHEN** 다른 사용자가 받은 커서로 `fetch_page`를 호출한다
- **THEN** `GW_CURSOR_INVALID`로 거부한다

### Requirement: 결과 형식
결과는 CSV 텍스트로 돌려줘야 하고(MUST), 권한 범위가 제한된 역할이면 결과 끝에 권한 범위 설명을 붙여야 한다(MUST).

#### Scenario: 범위 제한 역할의 빈 결과
- **WHEN** 범위가 제한된 역할의 결과가 0행이다
- **THEN** 응답에 권한 범위 설명이 들어 있어, 데이터 없음과 구분할 수 있다
