# Tasks

## 1. 설정과 오류 코드

- [ ] 1.1 `Limits`에 `max_calls_per_minute`(기본 120)·`queue_timeout_seconds`(기본 10), `ServiceConfig`에 `max_concurrent_queries`(기본 5), `ServerConfig`에 `metrics_enabled`(기본 false)를 추가한다. 확인: 기존 `config/example.yaml`이 그대로 읽히는 테스트
- [ ] 1.2 `errors.py`에 `GW_RATE_LIMITED`·`GW_BACKEND_BUSY`(둘 다 재시도 불가, 재시도 한도 제외)를 추가한다. 확인: `COUNTS_AGAINST_BUDGET`에 들어가지 않는다는 테스트

## 2. 핵심 로직 (service.py, state.py, metrics.py)

- [ ] 2.1 `state.py`에 `RateLimiter` 인터페이스와 슬라이딩 창 메모리 구현을 만든다. 확인: 한도 초과, 창이 지난 뒤 회복, 사용자별 분리 단위 테스트
- [ ] 2.2 `_call`에서 역할을 정한 직후 빈도 제한을 검사한다. 확인: `GW_RATE_LIMITED` 응답과 재시도 횟수가 늘지 않음을 보는 테스트
- [ ] 2.3 `run_query`의 뒷단 호출을 서비스별 세마포어와 `wait_for`로 감싼다. 확인: 느린 가짜 뒷단으로 `GW_QUERY_TIMEOUT`, 자리가 없을 때 `GW_BACKEND_BUSY`(실패 수 그대로) 테스트
- [ ] 2.4 뒷단 실행 오류 뒤 참조 테이블의 메타데이터 캐시를 지운다. 확인: DB 오류 뒤 `describe_table`이 뒷단을 다시 부르는 테스트
- [ ] 2.5 `_render_page`에 데이터 표시 줄을 넣는다. 확인: `run_query`·`fetch_page` 응답 모두에 표시 줄이 CSV 바로 앞에 있는 테스트
- [ ] 2.6 `metrics.py`(카운터, 지연 합계·개수, Prometheus 텍스트 출력)를 만들고 `_call`과 뒷단 실행에서 기록한다. 확인: 거부 코드 집계, 사용자 이름이 출력에 없음, 미등록 서비스가 `unknown`이 되는 테스트

## 3. HTTP 계층 (server.py)

- [ ] 3.1 서비스 경로 앞에 입장 미들웨어를 두어, 유효한 토큰이지만 역할이 없으면 403과 오류 본문·`insufficient_scope` 헤더를 돌려준다. 확인: 403 테스트, 토큰 없음·잘못된 토큰은 여전히 401인 테스트
- [ ] 3.2 `metrics_enabled`일 때만 `/metrics` 경로를 둔다. 확인: 켰을 때 200과 카운터, 껐을 때 404 테스트

## 4. 마무리

- [ ] 4.1 `config/example.yaml`, `docs/code-guide.ko.md`, `docs/porting-guide.ko.md`, README에 새 설정과 동작을 반영한다. 확인: 문서에 새 설정 4개와 오류 코드 2개가 나온다
- [ ] 4.2 `ruff check`, `ruff format --check`, `mypy src`, `pytest`가 모두 통과한다
- [ ] 4.3 보안 리뷰(reviewer)를 받고 지적을 반영한다. 시나리오 문서(tester)를 갱신한다
