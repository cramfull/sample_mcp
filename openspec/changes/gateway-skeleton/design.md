# Design

## Context

저장소에는 아직 코드가 없습니다. 동기는 proposal.md의 Why를 참고하세요. 개발 환경은 다음과 같습니다.

- Python 3.12, uv
- MCP Python SDK 2.4.0
  - 서버 클래스는 `MCPServer`이고, 인증은 `token_verifier` + `AuthSettings`를 씁니다.
  - 토큰은 `get_access_token()`, 헤더는 `Context.headers`로 꺼냅니다.
  - 예상한 실패는 `ToolError`로 돌려줍니다.
- sqlglot 30.x
- 실제 Trino, Oracle, IdP는 로컬에서 쓸 수 없습니다(Docker 미기동). 테스트는 가짜 뒷단으로 합니다.

## Goals / Non-Goals

**Goals:**
- MCP 프레임워크와 분리된 핵심 로직(`GatewayService`)을 둡니다. 툴 함수는 신원과 대화 ID만 꺼내 핵심 로직을 부르는 얇은 층으로 만듭니다. 핵심 로직은 MCP 없이 단위 테스트할 수 있게 합니다.
- 뒷단, 대화 상태 저장소, 기록 저장소를 인터페이스 뒤에 둡니다. 나중에 프록시나 자체 실행기, Redis, PostgreSQL로 바꿀 수 있게 합니다.

**Non-Goals:**
- 실제 DB 실행, EXPLAIN 기반 검사(P0 이후 뒷단이 정해진 뒤), Open WebUI 필터 함수, 쓰기 흐름(P3)
- 다중 복제본용 공유 저장소(인터페이스만)

## Decisions

### 1. 패키지 구성 (`src/query_gateway/`)

| 모듈 | 역할 |
|---|---|
| `config.py` | pydantic 설정 모델과 YAML 로더(서비스, 역할, 테이블, 한도, 인증, 기록) |
| `errors.py` | `GatewayError`(코드, 메시지, 힌트, retryable, source, db_error)와 코드 목록 |
| `identity.py` | `Identity`(사용자, 그룹, 대화 ID). `AccessToken` 클레임에서 만든다 |
| `auth.py` | `JwtTokenVerifier`(JWKS 또는 로컬 시험용 정적 키, iss·aud·exp 검증) |
| `authz.py` | 서비스 입장, 그룹 → 역할 결정, 연산 허용, 테이블 허용 |
| `guard.py` | sqlglot 기반 정적 검사와 LIMIT 주입. 결과는 `GuardResult(sql, operation, tables, notes)` |
| `state.py` | `ChatStateStore` 인터페이스와 메모리 구현(확인한 테이블, 실패 횟수, TTL) |
| `results.py` | 행 자르기, CSV, HMAC 서명 커서 |
| `backends/base.py` | `Backend` 프로토콜: `list_schemas`, `list_tables`, `describe_table`, `execute` |
| `backends/fake.py` | 테스트·데모용 메모리 뒷단 |
| `backends/trino_mcp.py`, `backends/executor.py` | 자리만 있는 어댑터(`NotImplementedError`, P0 결과로 구현) |
| `errors_map.py` | 뒷단·DB 오류 문자열 → 게이트웨이 오류 코드 |
| `audit.py` | `AuditSink`, `QueryLogSink` 인터페이스와 JSONL 구현, 마스킹, 보존 기간 정리 |
| `service.py` | `GatewayService`: 툴 7개의 핵심 로직 |
| `server.py` | 서비스별 `MCPServer`를 만들어 `/svc/<서비스>/mcp`로 묶는 Starlette 앱 |
| `__main__.py` | `python -m query_gateway --config ...`로 uvicorn 실행 |

### 2. 신원은 토큰에서만 읽기
- 툴 함수는 `get_access_token()`의 클레임(`sub`, 설정한 그룹 클레임)으로 `Identity`를 만듭니다. 툴 인자에는 신원 필드를 두지 않습니다.
- 대화 ID는 `X-OpenWebUI-Chat-Id` 헤더에서 읽습니다(영숫자·`_.:-` 128자 이내만 인정). stateless HTTP라 MCP 세션 ID가 없으므로, 헤더가 없거나 형식이 틀리면 사용자별 공용 버킷 `no-chat`을 씁니다. 헤더는 사용자가 바꿀 수 있으므로 재시도 한도는 보안 장치가 아니며, 남용은 사용자 단위 시간당 실패 상한(`max_failures_per_hour`)으로 막습니다.
- 다른 방법은 헤더로만 사용자를 받는 것인데, D2(OAuth 2.1)와 맞지 않아 쓰지 않습니다.

### 3. 서비스별 엔드포인트
- 서비스마다 `MCPServer` 인스턴스를 만들고 Starlette `Mount("/svc/<서비스>")`로 붙입니다. 각 앱은 `streamable_http_path="/mcp"`, `stateless_http=True`를 씁니다.
- 서비스 입장 제어(그룹 확인)는 툴 실행 시 `GatewayService`가 합니다. HTTP 단계의 403은 후속 작업입니다.
- 다른 방법인 서버 하나에서 서비스 인자를 받는 방식은 LLM이 서비스를 바꿀 수 있어 쓰지 않습니다.

### 4. 쿼리 검사(sqlglot)
- `sqlglot.parse(sql, read=dialect)`를 씁니다. 문장 수가 1이 아니면 거부합니다.
- 연산 분류는 AST 루트 타입으로 합니다.
  - Select/Union → SELECT
  - Insert, Update, Delete, Merge → 해당 연산
  - Create/Drop/Alter → DDL
  - 그 밖은 FORBIDDEN
- 테이블 추출은 `exp.Table` 전체를 모으고 CTE 이름을 뺍니다. 이름은 소문자로 바꾸고, 기본 카탈로그·스키마를 붙여 정규화합니다.
- 파티션 검사는 WHERE 트리에서 파티션 컬럼과 리터럴의 비교를 모아 하한과 상한을 구합니다(`=`, `IN`, `BETWEEN`, `>=`, `>`, `<=`, `<`). OR 아래 조건은 보수적으로 "닫히지 않음"으로 봅니다. 날짜 리터럴만 기간을 계산하고, 계산할 수 없는 식(함수 등)은 "닫히지 않음"으로 봅니다.
  - 정적 검사의 한계는 실행 계획 검사(P2)로 보완합니다.
- LIMIT 주입은 SELECT 루트에 limit이 없거나 상한보다 크면 `limit(상한+1)`로 바꿉니다. 1행을 더 가져와야 잘렸는지 알 수 있습니다. 생성은 `sql(dialect=...)`로 합니다. Oracle은 sqlglot이 `FETCH FIRST`로 바꿔 줍니다.

### 5. 실행 흐름(`run_query`)
1. 신원 → 역할 결정(입장 제어)
2. 재시도 한도 확인 → 넘었으면 `GW_RETRY_EXHAUSTED`
3. 검사 → 선행 조건(확인한 테이블) 확인
4. 뒷단 `execute(sql, user, max_rows, timeout)`
5. 행 자르기와 커서 발급 → CSV + 안내 + 권한 범위 설명
6. 실패하면 실패 횟수를 올리고 `attempt`를 채운 오류를 돌려줍니다. 성공하면 횟수를 초기화합니다.
7. 감사 로그와 질의 기록을 남깁니다.

선행 조건은 검사 다음에 둡니다. 그래야 파싱 오류나 금지 문장이 먼저 보고됩니다.

### 6. 페이지 나누기
- 스켈레톤에서는 첫 실행 결과(최대 행 수 상한까지)를 서버 메모리 결과 캐시에 두고, 커서로 다음 페이지를 꺼냅니다.
- 커서는 `base64(json{qid, offset, user, chat, exp})` + HMAC-SHA256 서명입니다. 서명 키는 설정이나 환경변수에서 받습니다.
- 다른 방법인 오프셋 쿼리 재실행은 비용이 크고 결과가 달라질 수 있어 뒤로 미룹니다.

### 7. 오류 전달
- 툴 함수는 `GatewayError`를 잡아 오류 형식 JSON을 메시지로 담은 `ToolError`를 던집니다(`is_error=true`).
- 예상하지 못한 예외는 `GW_INTERNAL`(재시도 불가)로 바꾸고, 내용은 로그에만 남깁니다.

### 8. 날짜 기준
- "오늘" 같은 상대 날짜는 에이전트가 만듭니다. 게이트웨이는 설정한 서비스 시간대를 `get_my_permissions`로 알려 주고, 힌트 예시 날짜도 그 시간대로 만듭니다.

## Risks / Trade-offs

- [정적 파티션 검사가 함수로 감싼 조건이나 바인드 변수를 막아 버림] → 보수적으로 거부하고, 힌트로 "파티션 컬럼에 함수를 씌우지 말고 리터럴 범위로"를 안내합니다. P2에서 EXPLAIN 기반 검사로 보완합니다.
- [메모리 결과 캐시는 복제본 간에 공유되지 않음] → 스켈레톤 한정. 인터페이스로 분리하고, 운영 전에 공유 저장소로 바꿉니다(NFR-3).
- [sqlglot 방언 차이] → Trino·Oracle 각각 테스트 케이스를 둡니다.
- [MCP SDK 2.x API 변화] → 버전을 `mcp>=2.4,<3`으로 고정합니다.

## Migration Plan

새 코드라 마이그레이션은 없습니다. 실행 방법은 다음과 같습니다.
- 로컬: `uv run python -m query_gateway --config config/example.yaml`
- 시험 토큰: 로컬 정적 키 모드에서 `scripts/dev_token.py`로 발급합니다.
