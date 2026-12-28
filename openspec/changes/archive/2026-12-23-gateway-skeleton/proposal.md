# Proposal

## Why

요구사항(`docs/requirements.ko.md`)과 결정 사항(D1~D12)은 정리됐지만 코드가 없습니다. P0 사전 검증(사용자 위임, 사내 LLM의 툴 호출)과 P1 읽기 전용 PoC를 진행하려면, 실제 DB와 IdP 없이도 테스트할 수 있는 게이트웨이 뼈대가 먼저 있어야 합니다.

## What Changes

- Python 패키지 `query_gateway`를 새로 만듭니다(uv, pytest, ruff, mypy).
- 서비스·역할 설정(YAML)을 읽습니다. 그룹 → 역할 → 허용 연산·엔진·스키마·테이블·한도를 정합니다.
- OAuth 2.1 리소스 서버로 동작합니다. IdP 토큰(JWT)을 JWKS로 검증하고, 사용자·그룹은 토큰에서만 읽습니다. 로컬 시험용 정적 키 검증기를 함께 둡니다.
- 쿼리 검사를 만듭니다.
  - 파싱, 단일 문장, 연산 분류, 금지 문장
  - 등록된 테이블, 파티션 조건 필수·닫힌 범위·최대 기간
  - `SELECT *` 제한, LIMIT 주입
- 공통 오류 형식(`GW_*` 코드, 힌트, 재시도 가능 여부)과 뒷단·DB 오류 변환 규칙을 만듭니다.
- 대화 단위 상태를 만듭니다. `describe_table` 선행 조건(`GW_CONTEXT_REQUIRED`)과 재시도 한도(`GW_RETRY_EXHAUSTED`)를 메모리 저장소로 구현하고, 인터페이스 뒤에 둡니다.
- 결과를 정리합니다. 행 수 상한, CSV 출력, 서명된 페이지 커서를 둡니다.
- 뒷단 인터페이스를 만듭니다. 테스트용 가짜 뒷단을 두고, txn2/mcp-trino 프록시와 자체 실행기는 자리만 만듭니다(P0 이후 구현).
- 감사 로그와 질의·답변 기록 인터페이스를 JSONL 파일로 구현합니다.
- MCP 서버를 만듭니다.
  - 툴 7개: `get_my_permissions`, `list_schemas`, `list_tables`, `describe_table`, `validate_query`, `run_query`, `fetch_page`
  - 서비스별 경로(`/svc/<서비스>/mcp`)의 streamable HTTP로 노출합니다.

## Capabilities

### New Capabilities
- `gateway-access`: 사용자 인증(토큰 검증), 서비스 입장 제어, 역할 결정, 역할별 툴·연산 허용
- `schema-context`: 쿼리를 만들기 전에 쓰는 컨텍스트 툴(권한, 스키마, 테이블, 테이블 설명)과 메타데이터 캐시
- `query-guard`: AI가 만든 SQL의 정적 검사 규칙과 거부 시 힌트
- `query-execution`: 쿼리 실행 흐름, 선행 조건, 재시도 한도, 결과 크기 제어, 페이지 나누기, 오류 형식
- `gateway-audit`: 감사 로그와 질의·답변 기록(기록 수준, 마스킹, 보존 기간)

### Modified Capabilities
없음 (기존 스펙 없음)

## Impact

- 새 코드: `src/query_gateway/`, `tests/`, `pyproject.toml`, `config/example.yaml`
- 새 의존성: MCP Python SDK, sqlglot, pydantic, PyYAML, PyJWT(JWKS), uvicorn/starlette(MCP SDK가 함께 가져옴)
- 실제 Trino·Oracle·IdP 연동, Open WebUI 필터 함수, 공유 저장소(Redis)는 이번 범위에 없습니다(P0·후속 변경).
