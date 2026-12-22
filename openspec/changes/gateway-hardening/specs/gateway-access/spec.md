## MODIFIED Requirements

### Requirement: 서비스 입장 제어
게이트웨이는 서비스별 경로마다 허용 그룹을 확인해야 한다(MUST). 사용자의 그룹 중 그 서비스의 역할에 매핑되는 것이 없으면 거부해야 한다(MUST). 토큰은 유효하지만 역할이 없는 요청은 MCP 요청 단계에서 HTTP 403으로 거부해야 하고(MUST), 응답 본문은 공통 오류 형식(`GW_FORBIDDEN_SERVICE`)이어야 한다(MUST). 토큰이 없거나 잘못된 요청은 지금처럼 HTTP 401이어야 한다(MUST).

#### Scenario: 다른 서비스 경로 접근
- **WHEN** 서비스 A의 그룹만 가진 사용자가 서비스 B 경로로 툴을 호출한다
- **THEN** `GW_FORBIDDEN_SERVICE`(재시도 불가)로 거부한다

#### Scenario: 역할 없는 사용자의 HTTP 요청
- **WHEN** 유효한 토큰을 가졌지만 서비스 B의 역할에 맞는 그룹이 없는 사용자가 서비스 B 경로로 MCP 요청을 보낸다
- **THEN** HTTP 403과 `GW_FORBIDDEN_SERVICE` 본문을 돌려주고, `WWW-Authenticate` 헤더에 `insufficient_scope`를 담는다

#### Scenario: 토큰 없는 요청은 여전히 401
- **WHEN** 토큰 없이 서비스 경로로 요청한다
- **THEN** HTTP 401과 `resource_metadata` 안내를 돌려준다

## ADDED Requirements

### Requirement: 호출 빈도 제한
게이트웨이는 사용자와 서비스의 조합마다 1분당 툴 호출 수를 제한해야 한다(MUST). 한도를 넘은 호출은 실행하지 않고 `GW_RATE_LIMITED`(재시도 불가)로 거부해야 하며(MUST), 힌트에 다시 시도할 수 있을 때까지의 대략적인 시간을 담아야 한다(MUST). 이 거부는 대화의 재시도 한도에 세지 않아야 한다(MUST NOT).

#### Scenario: 1분 한도 초과
- **WHEN** 한 사용자가 한 서비스에서 1분 안에 한도보다 많이 툴을 호출한다
- **THEN** 초과한 호출은 `GW_RATE_LIMITED`로 거부되고, 1분이 지나면 다시 호출할 수 있다

#### Scenario: 다른 사용자는 영향 없음
- **WHEN** 사용자 A가 한도에 걸렸다
- **THEN** 같은 서비스의 사용자 B 호출은 정상 처리된다
