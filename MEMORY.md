# MEMORY.md: 오류·해결·복구 기록

개발 중에 겪은 문제와 해결 방법을 모아 두는 공유 기록입니다. 같은 작업을 다시 할 때 시간을 줄이기 위해 씁니다.
설계 문서(`docs/requirements.ko.md`, `openspec/`)나 변경 이력(git)이 아닙니다.

## 사용 방법

**작업을 시작하기 전과 오류가 났을 때 먼저 검색합니다.**

```bash
grep -n -i "ORA-41900" MEMORY.md                 # 오류 코드·메시지 일부로 검색
grep -n -i "태그:.*guard" MEMORY.md              # 구성 요소 태그로 검색
grep -n -i -A12 "^### M-0007" MEMORY.md          # 항목 하나 전체 보기
grep -n "^### " MEMORY.md                        # 전체 항목 목록
```

**기록 기준:** 해결에 두 번 이상 시도했거나, 원인이 오류 메시지만으로는 분명하지 않았던 경우에 기록합니다. 단순 오타는 기록하지 않습니다.
**정확하게 유지:** 틀렸거나 더 이상 맞지 않는 항목은 고치거나 `상태: M-xxxx로 대체`로 표시합니다. 지우지 않습니다.
**작성 언어:** 본문은 한글로 씁니다. 오류 메시지, 명령어, 코드는 원문 그대로 둡니다.

태그 (하나 이상): `auth` `authz` `guard` `sql-parse` `trino` `oracle` `backend-mcp` `mcp-sdk` `openwebui` `pagination` `retry` `audit` `infra` `docker` `test` `tooling` `git` `ci`

## 항목 템플릿

```markdown
### M-0000 <한 줄 요약>
- 날짜: YYYY-MM-DD
- 태그: <태그>
- 상태: 해결 | 우회 | 미해결 | M-xxxx로 대체
- 증상: <정확한 오류 메시지·코드와 발생 위치>
- 원인: <확인된 근본 원인>
- 해결: <바꾼 내용. file:line 또는 명령어>
- 복구: <망가진 것이 있었다면 정상 상태로 되돌린 절차>
- 확인: <해결을 증명하는 명령어나 테스트>
- 관련: <M-xxxx, OpenSpec 변경, PR, 외부 링크>
```

---

## 기록

<!-- 오래된 것이 위, 새 것이 아래. 번호는 M-0001, M-0002, ... 순서대로 -->

### M-0001 원격 저장소가 SHA-256 형식이라 로컬(SHA-1) 저장소와 연결되지 않음
- 날짜: 2026-12-23
- 태그: git, tooling
- 상태: M-0002로 대체 (저장소를 SHA-1로 다시 만듦)
- 증상: `git ls-remote`가 보여 준 해시가 64자리였다(원격 main `1e53549...`). 로컬에서 `git init`으로 만든 저장소는 `git rev-parse --show-object-format` 결과가 `sha1`이라 원격과 히스토리를 공유할 수 없다.
- 원인: GitHub 저장소 `cramfull/sample_mcp`가 SHA-256 오브젝트 형식으로 만들어졌다. Git은 SHA-1 저장소와 SHA-256 저장소 사이의 fetch/push를 지원하지 않는다.
- 해결: 로컬에 커밋이 없었으므로 원격을 `git clone`하고, 기존 `.git`(기본 설정만 있음)을 백업한 뒤 클론의 `.git`으로 바꿨다. 작업 파일은 그대로 두었다.
- 복구: 새 환경에서는 `git init`을 쓰지 말고 `git clone https://github.com/cramfull/sample_mcp.git`를 쓴다. 꼭 init해야 하면 `git init --object-format=sha256`을 쓴다.
- 확인: `git rev-parse --show-object-format` → `sha256`, `git status -sb` → `## main...origin/main`
- 관련: CLAUDE.md "Git"

### M-0002 공개 저장소에 내부 정보가 올라가 저장소를 다시 만듦 (SHA-256 → SHA-1)
- 날짜: 2026-12-23
- 태그: git, tooling
- 상태: 해결
- 증상: 공개 저장소의 기능 브랜치 커밋에 내부 서비스 이름, 내부 문서 제목, 참고 저장소 이름이 들어갔다. 저장소를 지우고 다시 만든 뒤 push하자 `fatal: the receiving end does not support this repository's hash algorithm`가 났다.
- 원인: force-push만으로는 예전 커밋이 GitHub 활동 기록과 커밋 주소로 계속 보일 수 있다. `gh repo create`로 만든 새 저장소는 SHA-1 형식이라 SHA-256 로컬 저장소를 받지 못한다.
- 해결:
  - `gh auth refresh -h github.com -s delete_repo` → `gh repo delete` → `gh repo create --public`
  - 로컬 `.git`을 백업하고 `git init -b main`(SHA-1)으로 다시 만들었다.
  - Initial commit은 원래 작성자와 날짜로 다시 만들고, 설정 커밋 하나를 다시 만들었다.
  - 내부 정보는 `docs/internal/`(git 제외)로 옮기고, `scripts/git-hooks/pre-commit`이 금지어를 막게 했다.
- 복구: 클론한 뒤 `git config core.hooksPath scripts/git-hooks`를 실행하고, `docs/internal/`은 담당자에게 따로 받는다(git에 없음).
- 확인: `git rev-parse --show-object-format` → `sha1`, `git grep -i <금지어> $(git rev-list --all)` → 결과 없음
- 관련: M-0001, CLAUDE.md "Public repository hygiene"

### M-0003 MCP 요청이 421 Misdirected Request로 거부됨 (Invalid Host header)
- 날짜: 2026-12-23
- 태그: mcp-sdk, server, http
- 상태: 해결
- 증상: 정상 토큰으로 `POST /svc/<서비스>/mcp`를 보내도 `421 Misdirected Request`, 본문 `Invalid Host header`. 서버 로그에 `mcp.server.transport_security: Invalid Host header: 'test'`.
- 원인: MCP Python SDK 2.x의 `streamable_http_app()`은 `transport_security`를 주지 않으면 `host="127.0.0.1"` 기본값 때문에 DNS 리바인딩 보호를 켜고 `127.0.0.1:*`, `localhost:*`만 허용한다. httpx 테스트의 `base_url="http://test"`나 실제 배포 호스트 이름은 모두 막힌다.
- 해결: `ServerConfig.allowed_hosts`·`allowed_origins` 설정을 만들고 `server.py`에서 `TransportSecuritySettings(allowed_hosts=..., allowed_origins=...)`를 `streamable_http_app(..., transport_security=...)`에 넘긴다. 배포 시 실제 호스트 이름과 Open WebUI Origin을 설정에 추가한다.
- 복구: 없음
- 확인: `uv run pytest tests/test_server.py -q` (`test_tools_list_and_call_round_trip` 통과, `test_unknown_host_header_rejected`는 421)
- 관련: docs/porting-guide.ko.md 6절

### M-0004 pre-commit 훅이 `token` 변수에 `get_access_token()`을 대입하는 줄을 비밀값으로 오인해 커밋을 막음
- 날짜: 2026-12-23
- 태그: git, pre-commit
- 상태: 우회
- 증상: `pre-commit: staged changes look like they contain a secret value.` 금지어나 비밀값이 없는데도 커밋이 막혔다.
- 원인: 훅의 정규식 `(api[_-]?key|secret|password|token)\s*[:=]\s*["']?[A-Za-z0-9_\-]{16,}`가 `token` 변수 대입문의 오른쪽 `get_access_token`(16자 이상)에 걸린다. 이 기록처럼 문서에 그 줄을 그대로 인용해도 걸린다.
- 해결: 변수 이름을 `verified = get_access_token()`으로 바꿨다. 훅은 느슨하게 하지 않았고 `--no-verify`도 쓰지 않았다.
- 복구: 없음
- 확인: `git diff --cached -U0 | grep -E '^\+' | grep -iE '(api[_-]?key|secret|password|token)\s*[:=]\s*["'"'"']?[A-Za-z0-9_\-]{16,}'` → 결과 없음
- 관련: scripts/git-hooks/pre-commit

### M-0005 역할 없는 사용자의 "막 만료된 토큰"이 401이 아니라 403이 됨 (게이트웨이 입장 검사와 SDK 인증의 기준 차이)
- 날짜: 2026-12-23
- 태그: auth, mcp-sdk
- 상태: 해결
- 증상: 403 입장 미들웨어를 넣은 뒤, 10초 전에 만료된 토큰이 403 `insufficient_scope`를 받았다. 클라이언트는 403이면 토큰을 갱신하지 않으므로 갱신 흐름이 깨진다. `Bearer  <토큰>`(공백 두 칸)과 Authorization 헤더 중복도 SDK와 판정이 달랐다.
- 원인: 미들웨어가 토큰을 직접 파싱하고 `JwtTokenVerifier`만 불렀다. verifier는 `leeway_seconds=30` 안의 만료 토큰을 받아 주지만, SDK `BearerAuthBackend.authenticate`는 `expires_at < now`를 따로 엄격하게 보고, 헤더도 첫 번째 것의 `"Bearer "` 7자만 잘라 쓴다.
- 해결: 미들웨어가 SDK의 `BearerAuthBackend(verifier).authenticate(HTTPConnection(scope))`를 그대로 호출하게 바꿨다. 같은 요청에서 SDK가 토큰을 다시 검증하지 않도록 `auth.request_memo()`(ContextVar)로 결과를 재사용한다.
- 복구: 없음
- 확인: `uv run pytest tests/test_server.py::test_admission_agrees_with_sdk_on_what_is_a_valid_token tests/test_server.py::test_token_is_verified_once_per_request -q`
- 관련: src/query_gateway/server.py `AdmissionMiddleware`, src/query_gateway/auth.py. 참고: SDK 단계에서 만료는 leeway 없이 판정되므로 `auth.leeway_seconds`는 사실상 `nbf`/`iat`에만 의미가 있다.

### M-0006 CI의 `ruff format --check`가 문서(.md) 때문에 실패함
- 날짜: 2026-12-29
- 태그: ci, tooling
- 상태: 해결
- 증상: PR CI의 "Lint and format" 단계가 `1 file would be reformatted, 67 files already formatted`로 실패했다. 로컬 `ruff check .`와 pytest는 통과했다.
- 원인: 이 저장소의 ruff(0.17.x)는 마크다운 파일 안의 ```python 코드 블록도 포맷 검사한다. 새 문서 `docs/tools-reference.ko.md`의 코드 예시가 줄 길이·줄바꿈 규칙에 맞지 않았다. 커밋 전에 `ruff check`만 돌리고 `ruff format --check`를 빠뜨렸다.
- 해결: `uv run ruff format docs/tools-reference.ko.md`로 코드 블록을 고쳤다. 내용은 바뀌지 않는다.
- 복구: 없음
- 확인: `uv run ruff check . && uv run ruff format --check .` → `All checks passed!`, `68 files already formatted`
- 관련: .github/workflows/ci.yml. 문서에 파이썬 코드 예시를 넣었으면 커밋 전에 반드시 `ruff format --check .`까지 돌린다.
