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
- 상태: 해결
- 증상: `git ls-remote`가 보여 준 해시가 64자리였다(원격 main `1e53549...`). 로컬에서 `git init`으로 만든 저장소는 `git rev-parse --show-object-format` 결과가 `sha1`이라 원격과 히스토리를 공유할 수 없다.
- 원인: GitHub 저장소 `cramfull/sample_mcp`가 SHA-256 오브젝트 형식으로 만들어졌다. Git은 SHA-1 저장소와 SHA-256 저장소 사이의 fetch/push를 지원하지 않는다.
- 해결: 로컬에 커밋이 없었으므로 원격을 `git clone`하고, 기존 `.git`(기본 설정만 있음)을 백업한 뒤 클론의 `.git`으로 바꿨다. 작업 파일은 그대로 두었다.
- 복구: 새 환경에서는 `git init`을 쓰지 말고 `git clone https://github.com/cramfull/sample_mcp.git`를 쓴다. 꼭 init해야 하면 `git init --object-format=sha256`을 쓴다.
- 확인: `git rev-parse --show-object-format` → `sha256`, `git status -sb` → `## main...origin/main`
- 관련: CLAUDE.md "Git"
