# Tasks

## 1. 프로젝트 기반

- [x] 1.1 `pyproject.toml`에 의존성(`mcp>=2.4,<3`, sqlglot, pydantic, pyyaml, pyjwt[crypto])과 개발 도구(pytest, pytest-asyncio, ruff, mypy) 설정, pytest `integration` 마커 등록 — 확인: `uv sync`, `uv run ruff check .`, `uv run mypy src` 통과
- [x] 1.2 `config.py`와 `config/example.yaml`(가짜 뒷단, `svc_demo` 서비스, analyst·scoped 역할) — 확인: 설정 로드 단위 테스트

## 2. 접근 제어

- [x] 2.1 `errors.py` 오류 코드와 오류 형식 직렬화 — 확인: 단위 테스트(필드, retryable)
- [x] 2.2 `identity.py`, `auth.py`(JWKS·정적 키 JWT 검증, iss·aud·exp) — 확인: 정상·만료·서명 오류·aud 불일치 테스트
- [x] 2.3 `authz.py` 서비스 입장, 역할 결정, 연산·테이블 허용, 툴 노출 목록 — 확인: 권한 행렬 테스트

## 3. 쿼리 검사

- [x] 3.1 `guard.py` 파싱·단일 문장·연산 분류·금지 문장 — 확인: 여러 문장, SET SESSION, EXPLAIN ANALYZE, DELETE 분류 테스트
- [x] 3.2 테이블 추출과 등록 테이블 확인(CTE·서브쿼리·JOIN) — 확인: 테스트
- [x] 3.3 파티션 조건(없음·열린 범위·기간 초과·허용) — 확인: Trino·Oracle 각각 테스트
- [x] 3.4 `SELECT *` 규칙과 LIMIT 주입 — 확인: 테스트

## 4. 실행과 결과

- [x] 4.1 `state.py` 대화 상태(확인한 테이블 TTL, 실패 횟수) — 확인: 테스트
- [x] 4.2 `results.py` 행 자르기, CSV, 서명 커서(위조·만료·다른 사용자) — 확인: 테스트
- [x] 4.3 `backends/base.py`, `backends/fake.py`, 자리만 있는 `trino_mcp.py`·`executor.py`, `errors_map.py` — 확인: 오류 변환 테스트
- [x] 4.4 `audit.py` 감사 로그·질의 기록(JSONL, 기록 수준, 마스킹, 보존 기간 정리) — 확인: 테스트

## 5. 서비스와 서버

- [x] 5.1 `service.py` `GatewayService` 툴 7개 로직(선행 조건, 재시도 한도, 권한 범위 안내) — 확인: 시나리오 단위 테스트
- [x] 5.2 `server.py`, `__main__.py` 서비스별 MCPServer와 Starlette 마운트, 토큰·헤더에서 신원 추출 — 확인: 앱 생성 테스트와 인증 없는 요청 401 테스트
- [x] 5.3 `scripts/dev_token.py` 로컬 시험 토큰 발급 — 확인: 발급한 토큰이 검증기를 통과하는 테스트

## 6. 검토와 문서

- [x] 6.1 reviewer 보안 리뷰, 차단 항목 수정 — 확인: 남은 차단 항목 없음
- [x] 6.2 tester 정적 검사와 시나리오 문서 `docs/scenarios/gateway-skeleton.ko.md` — 확인: 파일과 정적 검사 결과
- [x] 6.3 README(한글) 실행 방법과 툴 목록, CLAUDE.md 명령어 갱신 — 확인: 문서에 적은 명령을 실제로 실행
