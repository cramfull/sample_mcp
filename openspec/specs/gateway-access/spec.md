# gateway-access Specification

## Purpose

게이트웨이에 들어오는 모든 요청의 사용자를 확인하고, 사용자가 속한 그룹으로 서비스 입장과 역할을 정해 허용되는 툴과 SQL 연산을 제한합니다.

## Requirements

### Requirement: 토큰 기반 사용자 확인
게이트웨이는 모든 요청에서 Bearer 토큰을 검증해야 한다(MUST). 사용자 ID와 그룹은 검증된 토큰의 클레임에서만 읽어야 하고, 툴 인자로 들어온 신원 값은 무시해야 한다(MUST).

#### Scenario: 토큰 없음
- **WHEN** Authorization 헤더 없이 MCP 요청이 들어온다
- **THEN** HTTP 401로 거부한다

#### Scenario: 서명이나 만료가 잘못된 토큰
- **WHEN** 서명이 맞지 않거나, 만료됐거나, `iss`·`aud`가 설정과 다른 토큰이 들어온다
- **THEN** HTTP 401로 거부한다

#### Scenario: 툴 인자로 신원을 바꾸려는 시도
- **WHEN** 툴 인자에 다른 사용자 이름이 들어 있다
- **THEN** 게이트웨이는 토큰의 사용자로만 처리하고, 인자의 값은 쓰지 않는다

### Requirement: 서비스 입장 제어
게이트웨이는 서비스별 경로마다 허용 그룹을 확인해야 한다(MUST). 사용자의 그룹 중 그 서비스의 역할에 매핑되는 것이 없으면 거부해야 한다(MUST).

#### Scenario: 다른 서비스 경로 접근
- **WHEN** 서비스 A의 그룹만 가진 사용자가 서비스 B 경로로 툴을 호출한다
- **THEN** `GW_FORBIDDEN_SERVICE`(재시도 불가)로 거부한다

### Requirement: 역할 결정과 연산 허용
게이트웨이는 설정의 순서대로 처음 맞는 그룹 매핑으로 역할을 하나 정해야 한다(MUST). 역할에 허용되지 않은 SQL 연산(SELECT, INSERT, UPDATE, DELETE, DDL 등)은 거부해야 한다(MUST).

#### Scenario: SELECT만 허용된 역할의 DELETE
- **WHEN** SELECT만 허용된 역할이 DELETE 문을 실행하려 한다
- **THEN** `GW_OPERATION_DENIED`(재시도 불가)로 거부하고, 허용된 연산 목록을 힌트로 준다

### Requirement: 툴 목록 필터링
게이트웨이는 역할이 쓸 수 없는 툴을 툴 목록에서 빼야 한다(MUST).

#### Scenario: 쓰기 권한 없는 역할
- **WHEN** 쓰기 연산이 없는 역할이 툴 목록을 요청한다
- **THEN** 쓰기용 툴은 목록에 없다
