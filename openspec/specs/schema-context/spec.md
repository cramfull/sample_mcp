# schema-context Specification

## Purpose

에이전트가 SQL을 만들기 전에, 사용자 권한 범위 안의 스키마·테이블·컬럼·파티션 정보를 짧게 얻게 해 줍니다.

## Requirements

### Requirement: 내 권한 조회
`get_my_permissions`는 사용자, 서비스, 역할, 허용 연산, 엔진, 허용 스키마, 행 수 상한, 최대 기간, 재시도 한도, 권한 범위 설명을 돌려줘야 한다(MUST).

#### Scenario: 범위가 제한된 역할
- **WHEN** 데이터 범위가 제한된 역할이 `get_my_permissions`를 호출한다
- **THEN** 응답에 권한 범위 설명이 들어 있다

### Requirement: 스키마와 테이블 목록
`list_schemas`와 `list_tables`는 역할에 허용된 스키마와 등록된 테이블만 돌려줘야 한다(MUST). `list_tables`는 키워드로 이름과 설명을 거를 수 있어야 한다(MUST).

#### Scenario: 허용되지 않은 스키마 요청
- **WHEN** 역할에 없는 스키마로 `list_tables`를 호출한다
- **THEN** `GW_TABLE_NOT_ALLOWED`로 거부한다

#### Scenario: 키워드 검색
- **WHEN** `list_tables(keyword="load")`를 호출한다
- **THEN** 이름이나 설명에 "load"가 들어 있는 등록된 테이블만 돌려준다

### Requirement: 테이블 설명
`describe_table`은 컬럼 이름·타입·설명, 파티션 컬럼, 최대 조회 기간을 돌려줘야 한다(MUST). 테이블 데이터를 읽지 않고 메타데이터만 써야 한다(MUST). 호출 결과는 같은 대화에서 그 테이블을 확인했다는 기록으로 남아야 한다(MUST).

#### Scenario: 파티션 테이블 설명
- **WHEN** 파티션 테이블에 `describe_table`을 호출한다
- **THEN** 파티션 컬럼과 "이 컬럼 조건이 필수"라는 안내가 결과에 들어 있다

#### Scenario: 등록되지 않은 테이블
- **WHEN** 역할에 등록되지 않은 테이블을 설명하려 한다
- **THEN** `GW_TABLE_NOT_ALLOWED`로 거부한다

### Requirement: 메타데이터 캐시
게이트웨이는 메타데이터를 설정한 TTL 동안 캐시해야 하고(MUST), TTL이 지나면 뒷단에서 다시 읽어야 한다(MUST).

#### Scenario: TTL 안의 재조회
- **WHEN** TTL 안에 같은 테이블을 다시 설명한다
- **THEN** 뒷단을 다시 호출하지 않는다
