# 수기 이식 가이드 (gateway-skeleton + gateway-hardening)

이 저장소의 코드를 **다른 환경(예: 외부 저장소를 바로 가져올 수 없는 사내망)에 손으로 옮길 때** 보는 문서입니다.
모듈별 설명은 [코드 설명서](code-guide.ko.md)에 있고, 여기서는 **옮기는 순서, 꼭 지켜야 하는 부분, 버전에 민감한 부분, 옮긴 뒤 점검**을 정리합니다.

## 1. 준비물과 버전

| 항목 | 이 저장소에서 쓴 버전 | 비고 |
|---|---|---|
| Python | 3.12 | `StrEnum`, `X | Y` 타입, `datetime.UTC` 사용 → 3.11 이상 필수 |
| mcp (공식 Python SDK) | 2.4.0 (`>=2.4,<3`) | **1.x와 API가 다릅니다.** 아래 4절 |
| sqlglot | 30.41.0 | 노드 이름·인자 키가 버전마다 조금씩 다름. 아래 5절 |
| pydantic | 2.x | `model_validate`, `ConfigDict(extra="forbid", frozen=True)` |
| PyJWT[crypto] | 2.x | `PyJWKClient`, RS256/ES256에 `cryptography` 필요 |
| PyYAML, uvicorn, starlette | 최신 | starlette는 mcp가 함께 설치 |
| 개발용 | pytest, pytest-asyncio, ruff, mypy, httpx, types-pyyaml | 사내에 미러가 없으면 테스트만이라도 pytest로 |

사내 패키지 미러에 위 버전이 없으면, **가장 가까운 버전으로 설치한 뒤 5절의 확인 코드를 먼저 돌려** 노드 이름이 같은지 봅니다.

## 2. 옮기는 순서 (의존 순서)

아래 순서대로 옮기면 각 단계에서 import 오류 없이 바로 확인할 수 있습니다.

| 단계 | 파일 | 의존 | 옮긴 뒤 확인 |
|---|---|---|---|
| 1 | `errors.py` | 없음 | `GatewayError(Code.SELECT_STAR, "x").to_json()` 출력 |
| 2 | `config.py` | 없음 | `load_config("config/example.yaml")` |
| 3 | `identity.py` | errors | `Identity.from_claims({"sub":"a","groups":["g"]}, ...)` |
| 4 | `auth.py` | config | 시험 토큰을 `verify_token`으로 검증 |
| 5 | `authz.py` | config, errors, identity | `resolve_access` |
| 6 | `guard.py` | authz, config, errors | `tests/test_guard.py` |
| 7 | `state.py`, `results.py` | errors | `tests/test_components.py` 일부 |
| 8 | `backends/*` | config | `FakeBackend.from_config` |
| 9 | `errors_map.py` | errors | 오류 문자열 몇 개를 넣어 코드 확인 |
| 10 | `audit.py` | config | JSONL 파일 생성 확인 |
| 11 | `service.py` | 위 전부 | `tests/test_service.py` |
| 12 | `server.py`, `__main__.py` | 위 전부 + mcp | `tests/test_server.py`, 실제 기동 |
| 13 | `scripts/dev_token.py`, `config/example.yaml` | PyJWT | 발급 토큰으로 접속 |

테스트 파일(`tests/`)도 함께 옮기기를 강하게 권합니다. 옮겨 적다 생긴 오타는 테스트가 가장 빨리 잡습니다. 특히 `test_guard.py`는 **보안 회귀 테스트**입니다.

## 3. 꼭 지켜야 하는 부분 (빠뜨리면 보안 구멍)

옮기면서 줄이거나 바꿔도 되는 부분과, **절대 바꾸면 안 되는 부분**을 구분합니다.

### 3.1 인증·신원

- [ ] `auth.py`의 `jwt.decode(..., algorithms=cfg.algorithms, audience=..., issuer=..., options={"require": ["exp","iss","aud", user_claim]})` — 알고리즘 목록을 비우거나 `verify_signature: False`를 넣으면 안 됩니다.
- [ ] `verify_token`은 실패 시 **예외가 아니라 `None`** 을 돌려줘야 SDK가 401을 보냅니다.
- [ ] 툴 함수 인자에 사용자·그룹·역할·서비스를 **추가하지 않습니다.** 신원은 `get_access_token().claims`에서만.
- [ ] jwks 모드의 `algorithms`는 비대칭(RS*/PS*/ES*/EdDSA)만 — 설정 검증이 막습니다.
- [ ] `static` 모드는 로컬 전용. 운영 설정은 `mode: jwks`, `jwks_url`, `issuer`, `audience`를 회사 IdP 값으로.
- [ ] 토큰 문자열을 로그·감사 기록·오류 메시지에 넣지 않습니다.

### 3.2 SQL 검사 (`guard.py`)

- [ ] **허용 목록 방식**: `_OPERATION_TYPES`에 없는 최상위 노드는 모두 거부합니다. "금지 목록에 있으면 거부"로 바꾸면 `SET SESSION`, `CALL`, `EXPLAIN ANALYZE`(실제로 실행됨) 같은 문장이 새어 나갑니다.
- [ ] 문장이 정확히 1개인지 확인(`len(statements) != 1`).
- [ ] 테이블은 **스코프 단위**(`traverse_scope`)로 해석합니다. 트리 전체의 CTE 이름을 모아 "그 이름이면 건너뛴다"로 바꾸면, 안쪽 스코프의 CTE 이름으로 바깥의 실제 테이블을 가리는 우회가 생깁니다(리뷰에서 재현됨).
- [ ] 마지막 안전장치: 트리의 **모든** `exp.Table` 노드가 '해석된 실제 테이블' 또는 'CTE 참조'여야 합니다. 둘 다 아니면 거부.
- [ ] 테이블 함수(`TABLE(query(...))`, `exp.Table.this`가 Identifier가 아님)는 거부. 커넥터를 통해 임의 원격 조회가 가능합니다.
- [ ] 파티션 컬럼은 **그 테이블의 별칭으로 한정된 것**만 인정하고, 한정자 없는 컬럼은 소스가 하나일 때만 인정합니다. `table.name`도 받아 주면 self-join 한쪽이 무제한이 됩니다.
- [ ] `AS t(a, b, ...)`처럼 테이블 별칭에 컬럼 목록을 붙이는 형태는 거부. 위치로 컬럼 이름이 바뀌어 `t.dt`가 실제로는 다른 컬럼일 수 있습니다.
- [ ] 소스 개수는 `scope.selected_sources`로 셉니다. `scope.sources`는 앞에서 정의된 CTE까지 포함해 정상 쿼리를 막습니다.
- [ ] `TO_DATE`·`date_parse`는 형식이 ISO일 때만 경계로 인정.
- [ ] 경계 값은 **허용 목록**(리터럴, `DATE '...'`/CAST, `TO_DATE(리터럴)`)만. "식 안의 첫 리터럴"을 쓰면 `DATE 'x' - INTERVAL '9999' DAY`가 하루짜리로 계산됩니다.
- [ ] 파티션 범위는 **AND로 연결된 조건만** 인정합니다. OR 아래 조건, 함수로 감싼 컬럼, 리터럴이 아닌 값은 범위가 아닙니다. 이 규칙을 느슨하게 하면 `dt > '2000-01-01'` 같은 전체 스캔이 통과합니다.
- [ ] 쓰기 연산은 권한이 있어도 `run_query`에서 실행하지 않습니다(승인 흐름 전까지).
- [ ] LIMIT는 `max_rows + 1`. 이 "+1"이 잘림 감지에 쓰입니다(`service.py`의 `truncated`).
- [ ] 한정된 함수 호출(`pkg.func()`)과 `dbms_`/`utl_` 함수 거부.

### 3.3 흐름 강제 (`service.py`)

- [ ] `run_query`/`validate_query`는 `describe_table`로 확인 안 한 테이블이 있으면 거부(`GW_CONTEXT_REQUIRED`).
- [ ] 재시도 예산은 **게이트웨이가 셉니다.** 재시도 가능한 코드만 세고(`COUNTS_AGAINST_BUDGET`), 성공하면 초기화, 한도에 닿으면 `GW_RETRY_EXHAUSTED`.
- [ ] `_call()`의 `except Exception` → `GW_INTERNAL` 변환. 이 처리가 없으면 내부 예외 메시지가 에이전트에게 그대로 갑니다.
- [ ] 감사 로그는 `finally`에서. 거부된 요청도 반드시 남습니다.
- [ ] 호출 빈도 제한은 **역할을 정한 뒤**에 검사합니다. 앞에 두면 권한 없는 사용자의 호출이 `GW_RATE_LIMITED`로 보여 원인이 가려집니다.
- [ ] 403 입장 검사는 SDK의 `BearerAuthBackend.authenticate`로 토큰을 판정합니다. 직접 파싱하지 않습니다(M-0005). 403도 감사 로그에 남깁니다.
- [ ] `_call`에서 `asyncio.CancelledError`를 따로 잡아 `cancelled`로 기록합니다. `except Exception`은 이 예외를 잡지 못해 성공으로 기록됩니다.
- [ ] 뒷단 호출은 서비스별 세마포어(`max_concurrent_queries`)와 `asyncio.wait_for`(`query_timeout_seconds + timeout_grace_seconds`)로 감쌉니다. 세마포어는 `finally`에서 반드시 놓습니다. 시간 제한이 걸려도 DB 쿼리는 계속 돌 수 있으니 엔진 쪽 시간 제한을 끄지 않습니다.
- [ ] `GW_RATE_LIMITED`·`GW_BACKEND_BUSY`는 재시도 예산에 세지 않습니다(`retryable=False`라 `COUNTS_AGAINST_BUDGET`에서 자동으로 빠짐).
- [ ] 뒷단이 쿼리를 거부하면(`BackendError`) 그 쿼리의 테이블 메타데이터 캐시를 지웁니다. guard 거부에서는 지우지 않습니다.

### 3.4 결과·기록

- [ ] 커서는 HMAC 서명 + (사용자·대화·서비스·역할) 바인딩 해시 + 만료 확인. 비교는 `hmac.compare_digest`. 페이로드에 사용자 ID를 평문으로 넣지 않습니다.
- [ ] `GATEWAY_CURSOR_SECRET`은 32자 이상 무작위 값, 환경 변수로만.
- [ ] `errors_map._trim`: DB 오류는 첫 줄 500자까지만.
- [ ] `full` 기록 수준의 민감 컬럼 마스킹. 이름만 비교하면 `owner_email AS e`로 피할 수 있으므로 guard의 `masked_outputs`를 함께 씁니다.
- [ ] 뒷단 연결 오류 원문은 서버 로그에만. 에이전트에게는 `GW_BACKEND_UNAVAILABLE`만.
- [ ] 결과 CSV 바로 앞에 `data:` 표시 줄. `run_query`와 `fetch_page`가 같은 `_render_page`를 쓰므로 한 곳만 고치면 됩니다.
- [ ] 지표 레이블에 사용자 이름·SQL을 넣지 않습니다. 모르는 서비스 이름은 `unknown`으로.

### 3.5 운영 환경 쪽 (코드 밖)

- [ ] Trino: `*.query-partition-filter-required=true`, `query.max-scan-physical-bytes`, `query.max-execution-time`, 읽기 전용 계정.
- [ ] Oracle: 읽기 전용 계정, 프로파일·Resource Manager 제한, 프록시 인증.
- [ ] 뒷단 MCP와 DB 자격 증명은 내부망에만. 사용자 토큰을 뒷단으로 넘기지 않습니다.

## 4. MCP Python SDK 2.x에서 주의할 점

1.x 예제를 그대로 옮기면 동작하지 않습니다. 이 코드가 쓰는 2.x API:

| 용도 | 2.x (이 코드) | 1.x에서 흔히 보이는 형태 |
|---|---|---|
| 서버 클래스 | `from mcp.server.mcpserver import MCPServer, Context` | `from mcp.server.fastmcp import FastMCP` |
| 인증 | `MCPServer(token_verifier=..., auth=AuthSettings(issuer_url, resource_server_url, validate_token_resource=False))` | 버전에 따라 다름 |
| 토큰 꺼내기 | `from mcp.server.auth.middleware.auth_context import get_access_token` → `.claims` | `.claims` 필드가 없는 버전도 있음 |
| 툴 오류 | `from mcp.server.mcpserver.exceptions import ToolError` | `fastmcp.exceptions` |
| HTTP 앱 | `server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True)` | `streamable_http_path`를 설정으로 줌 |
| 여러 서버 마운트 | 바깥 Starlette의 lifespan에서 각 `server.session_manager.run()`을 함께 실행 | — |
| 툴 목록 필터 | `list_tools()`를 재정의(`ServiceMCPServer`) | — |
| 요청 헤더 | `ctx.headers` | `ctx.request_context.request.headers` |

**설치된 버전이 다르면** 먼저 확인합니다.

```bash
python -c "import mcp, importlib.metadata as m; print(m.version('mcp'))"
python -c "from mcp.server.mcpserver import MCPServer; help(MCPServer.__init__)" | head -40
python -c "from mcp.server.auth.provider import AccessToken; print(AccessToken.model_fields.keys())"
```

`AccessToken`에 `claims`가 없다면 `auth.py`에서 `AccessToken`을 상속해 `claims`를 추가하거나, 검증한 클레임을 `contextvars`로 넘기는 방식으로 바꿉니다.

중첩 마운트에서 SDK가 만드는 보호 리소스 메타데이터 경로는 하위 앱 기준이 되므로, `server.py`처럼 **바깥 앱에 `create_protected_resource_routes`를 따로 등록**해야 `/.well-known/oauth-protected-resource/svc/<서비스>/mcp`가 맞게 응답합니다.

## 5. sqlglot 버전에 민감한 부분

옮긴 환경의 sqlglot으로 아래를 먼저 돌려 결과가 같은지 확인합니다. 다르면 `guard.py`의 해당 줄을 고칩니다.

```python
import sqlglot
from sqlglot import exp

print(hasattr(exp, "Expr"), hasattr(exp, "SetOperation"))  # True True (이전 버전은 exp.Expression, exp.Union)
s = sqlglot.parse_one("SELECT a FROM t JOIN u ON t.a=u.a WHERE dt='2026-12-01'", read="trino")
print([k for k, v in s.args.items() if v])  # ['expressions', 'from_', 'joins', 'where'] (이전 버전은 'from')
o = sqlglot.parse_one("SELECT a FROM t FETCH FIRST 5 ROWS ONLY", read="oracle")
print(type(o.args.get("limit")).__name__)  # Fetch
print(
    sqlglot.parse_one("SELECT a FROM t", read="oracle").limit(1001).sql("oracle")
)  # ... FETCH FIRST 1001 ROWS ONLY
print(type(sqlglot.parse_one("SET SESSION x = 1", read="trino")).__name__)  # Set
print(type(sqlglot.parse_one("EXPLAIN ANALYZE SELECT 1", read="trino")).__name__)  # Command
print(
    repr(sqlglot.parse_one("SELECT utl_http.request('x') FROM t", read="trino").expressions[0])[:40]
)  # Dot(...
```

| 확인 항목 | 이 코드의 처리 | 다를 때 |
|---|---|---|
| `exp.Expr` 없음 | — | `exp.Expression`으로 바꿈 |
| `exp.SetOperation` 없음 | — | `exp.Union`(+ `Intersect`, `Except`) |
| FROM 키가 `from` | `select.args.get("from_") or select.args.get("from")`로 둘 다 처리 | 그대로 둬도 됨 |
| Oracle `FETCH` | `_current_limit`에서 `exp.Fetch`의 `count` | 노드 이름 확인 |
| 한정 함수 호출 | `exp.Dot`의 `expression`이 `exp.Func` | 다른 노드면 그 이름으로 |
| 스코프 해석 | `sqlglot.optimizer.scope.traverse_scope`, `Scope.sources`(별칭 → `exp.Table` 또는 `Scope`) | 이 함수가 없으면 guard를 옮기지 말고 버전을 맞춥니다. 보안의 핵심입니다 |
| 테이블 함수 | `TABLE(...)`이 `exp.Table(this=Anonymous)` | 노드 모양 확인 후 `_real_sources`의 판정 수정 |
| Oracle 날짜 리터럴 | `DATE '...'` → `DateStrToDate`, `TIMESTAMP '...'` → `StrToTime(format=...)`, `TO_DATE` → `StrToDate(format=...)` | 노드 이름이 다르면 `_literal_value`에 추가. 빠지면 Oracle의 정상 쿼리가 모두 UNBOUNDED |
| `DATE '...'` | `Cast(Literal)` → `_literal_value`가 안쪽 리터럴을 찾음 | 그대로 |
| `TO_DATE(...)` | `StrToDate(Literal, format)` → 첫 리터럴 사용 | 그대로 |

## 6. 회사 환경에 맞춰 바꿀 설정

`config/example.yaml`을 복사해 사내용 설정을 만듭니다(사내 설정 파일은 공개 저장소에 올리지 않습니다).

| 키 | 바꿀 내용 |
|---|---|
| `auth.mode` | `jwks` |
| `auth.issuer`, `auth.jwks_url`, `auth.audience` | 회사 IdP 값 |
| `auth.user_claim`, `auth.groups_claim` | IdP가 사용자 ID·그룹을 담는 클레임 이름(예: `preferred_username`, `groups`) |
| `auth.resource_server_url` | 사용자가 접속하는 게이트웨이의 외부 URL |
| `server.host/port` | 배포 환경 값 |
| `server.allowed_hosts`, `server.allowed_origins` | 사용자가 접속하는 호스트 이름(예: `gateway.example:443`, `gateway.example:*`)과 Open WebUI의 Origin. 빠뜨리면 모든 요청이 **421 Misdirected Request** |
| `services[].tables` | 실제 테이블, 파티션 컬럼·형식, 최대 일수, 민감 컬럼 |
| `services[].roles` | LDAP 그룹 → 역할, 허용 테이블, 범위 안내(`scope`), 기록 수준 |
| `services[].backend` | P0 확인 후 `trino_mcp` 또는 `executor`, `url`, `token_env` |
| `services[].max_concurrent_queries` | 뒷단 연결 풀 크기에 맞춤(기본 5). 복제본마다 따로 셈 |
| `limits.max_calls_per_minute`, `limits.queue_timeout_seconds`, `limits.query_timeout_seconds` | 호출 빈도(기본 120/분), 뒷단 자리 대기(10초), 실행 시간(60초). 실행 시간은 엔진 설정보다 조금 길게 |
| `server.metrics_enabled` | 내부망에서 지표를 수집할 때만 `true` |
| `logging.*` | 로그 경로(나중에 PostgreSQL) |

환경 변수: `GATEWAY_CURSOR_SECRET`(필수), `GATEWAY_DEV_JWT_SECRET`(로컬만), 뒷단 서비스 토큰(`token_env`에 적은 이름), `LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL`(Open WebUI 쪽).

## 7. 옮긴 뒤 점검표

1. [ ] `ruff check`, `mypy src`(가능하면), `pytest -q` — 이 저장소 기준 165개 통과.
2. [ ] `python -m query_gateway --config <설정>` 기동, 토큰 없이 `POST /svc/<서비스>/mcp` → **401** 이고 `WWW-Authenticate`에 `resource_metadata`가 있음.
3. [ ] `GET /.well-known/oauth-protected-resource/svc/<서비스>/mcp` → 200, `resource`가 엔드포인트 URL.
   - 실제 호스트 이름으로 호출해 421이 나오면 `server.allowed_hosts`를 확인합니다.
4. [ ] 회사 IdP 토큰으로 `tools/list` → 역할에 맞는 툴만 보임. 그 서비스의 그룹이 없는 사용자는 **HTTP 403**(`GW_FORBIDDEN_SERVICE`).
5. [ ] `describe_table` 없이 `run_query` → `GW_CONTEXT_REQUIRED`.
6. [ ] 파티션 조건 없는 쿼리 → `GW_PARTITION_MISSING`, 힌트에 오늘 날짜 예시.
7. [ ] `DELETE ...` → 읽기 전용 역할이면 `GW_OPERATION_DENIED`(retryable=false).
8. [ ] 같은 대화에서 3번 실패 → 4번째는 `GW_RETRY_EXHAUSTED`.
9. [ ] 큰 결과 → `next_page` 커서, 다른 사용자 토큰으로 `fetch_page` → `GW_CURSOR_INVALID`.
10. [ ] `logs/audit.jsonl`에 토큰이 없고, 거부된 호출도 기록됨.
11. [ ] 1분에 `max_calls_per_minute`보다 많이 부르면 `GW_RATE_LIMITED`. `metrics_enabled: true`면 `GET /metrics`에 호출 수가 보이고 사용자 이름은 없음.

## 8. 아직 남은 일 (운영 전 필수)

- P0: txn2/mcp-trino의 사용자 위임(impersonation) 지원 확인 → `backends/trino_mcp.py` 구현 또는 자체 실행기.
- Oracle 실행기(프록시 인증) 구현.
- `EXPLAIN (TYPE IO)` 기반 실제 파티션 범위 검사(P2). 지금은 WHERE 정적 분석만 합니다.
- 공유 상태 저장소(Redis 등)와 PostgreSQL 기록 저장소 — 여러 인스턴스로 띄우기 전 필수.
- Open WebUI 필터 함수로 질문·답변 기록(FR-12)과 `chat_id` 연결.
- 쓰기 연산 승인 흐름(P3).
