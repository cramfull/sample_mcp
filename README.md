# query-gateway MCP

Open WebUI 기반 자연어 운영 에이전트가 데이터베이스를 조회할 때 거치는 **사용자 정의 MCP 서버(쿼리 게이트웨이)** 입니다.
사용자가 닿을 수 있는 유일한 입구이며, 뒤쪽의 DB MCP(trino-mcp, oracle-mcp)나 자체 실행기로 승인된 쿼리만 넘깁니다.

> 현재 상태: **뼈대(P1 읽기 전용)**. 실제 IdP·DB 연동은 아직 없고, 가짜(fake) 뒷단으로 동작합니다.
> 요구사항은 [`docs/requirements.ko.md`](docs/requirements.ko.md), 현재 스펙은 [`openspec/specs/`](openspec/specs/), 진행 중인 설계는 [`openspec/changes/`](openspec/changes/)(끝난 변경은 `archive/`)에 있습니다.

## 하는 일

1. **인증**: OAuth 2.1 리소스 서버로서 운영 IdP가 발급한 JWT를 검증합니다(JWKS). 사용자와 그룹은 토큰에서만 가져옵니다.
2. **권한**: 그룹 → 역할 → 허용 연산(SELECT 등)·테이블. 역할에 맞는 툴만 보여 줍니다.
3. **문맥 제공**: 테이블 목록, 컬럼·설명, 파티션 컬럼과 조회 규칙을 SQL 작성 전에 알려 줍니다.
4. **쿼리 검사**: 단일 SELECT인지, 등록된 테이블인지, 파티션 조건이 닫힌 범위이고 최대 일수 이내인지, `SELECT *`가 아닌지 확인하고 행 제한(LIMIT)을 넣습니다.
5. **실행과 결과**: 뒷단에 실행을 맡기고 행 수 상한·페이지(서명된 커서)·CSV로 돌려줍니다.
6. **고칠 수 있는 오류**: 실패하면 `error_code`, `hint`, `retryable`, `attempt`가 담긴 정형 오류를 돌려줘 에이전트가 고쳐서 다시 시도하게 합니다(대화당 최대 3회).
7. **기록**: 모든 툴 호출의 감사 로그와, 역할별 수준(off/metadata/query/full)에 따른 질의 기록을 남깁니다.
8. **보호 장치**: 사용자·서비스별 호출 빈도 제한, 서비스별 동시 실행 수와 실행 시간 제한, 서비스 권한이 없으면 HTTP 403, 운영 지표(`/metrics`, 선택).

## 툴 (서비스마다 `/svc/<service>/mcp`)

| 툴 | 설명 |
|---|---|
| `get_my_permissions` | 내 역할, 허용 연산, 스키마, 한도, 오늘 날짜(서비스 시간대), 데이터 범위 |
| `list_schemas` | 조회 가능한 스키마 |
| `list_tables` | 조회 가능한 테이블(스키마·키워드 필터) |
| `describe_table` | 컬럼, 설명, 파티션 컬럼과 규칙. **쿼리 전에 반드시 호출** |
| `validate_query` | 실행 없이 검사만, 실제로 실행될 SQL을 돌려줌 |
| `run_query` | SELECT 실행. CSV + 행 수 + `next_page` 커서 |
| `fetch_page` | 다음 페이지 |

## 빠른 시작 (로컬, 가짜 뒷단)

```bash
uv sync
cp .env.example .env   # 아래 두 값을 채움
export GATEWAY_CURSOR_SECRET=$(python -c "import secrets;print(secrets.token_urlsafe(48))")
export GATEWAY_DEV_JWT_SECRET=$(python -c "import secrets;print(secrets.token_urlsafe(48))")

uv run python -m query_gateway --config config/example.yaml     # http://127.0.0.1:8000/svc/svc_demo/mcp

# 다른 터미널: 시험 토큰 발급 (같은 GATEWAY_DEV_JWT_SECRET 필요)
uv run python scripts/dev_token.py --user alice --groups svc-demo-analyst
```

MCP 클라이언트(예: MCP Inspector, Open WebUI)에서 `Authorization: Bearer <토큰>` 헤더로 접속합니다.
`auth.mode: static`은 로컬 전용입니다. 공유 환경에서는 `mode: jwks`와 운영 IdP 값을 씁니다.

## 개발 명령

```bash
uv run pytest -q                          # 단위 테스트
uv run pytest tests/test_guard.py -q      # 한 파일
uv run ruff check . && uv run ruff format --check .
uv run mypy src
```

## 문서

- [코드 설명서](docs/code-guide.ko.md): 모듈별 역할과 주요 흐름
- [수기 이식 가이드](docs/porting-guide.ko.md): 다른 환경에 손으로 옮길 때의 순서, 핵심 포인트, 함정, 점검표
- [MCP 툴 코드 설명서](docs/tools-reference.ko.md): 툴 7개의 코드와 줄별 설명, 호출 예시
- 시나리오 목록: 작업 단위별 자연어 질문 시나리오와 예상 동작
  - [뼈대](docs/scenarios/gateway-skeleton.ko.md)
  - [보호 장치](docs/scenarios/gateway-hardening.ko.md)
- [요구사항](docs/requirements.ko.md), [오류 기록(MEMORY.md)](MEMORY.md)
