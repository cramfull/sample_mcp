## 요약
<!-- 이 PR이 무엇을 왜 바꾸는지 한두 문장 -->

## 관련 요구사항·스펙
- OpenSpec 변경: `openspec/changes/<이름>/`
- 요구사항: FR-x.x, NFR-x

## 변경 내용
- 

## 검증
| 검사 | 결과 |
|---|---|
| ruff / format | |
| mypy | |
| 단위 테스트 | |
| 통합 테스트 | |
| 리뷰어(보안) | 차단 항목 없음 / 남은 항목: |

## 확인할 점
<!-- 리뷰할 때 특히 봐야 할 부분, 남은 결정, 후속 작업 -->

## 체크리스트
- [ ] 비밀값(토큰, 비밀번호, 키)이 들어 있지 않다
- [ ] 보안 관련 코드(auth, guard, policy, backend)는 reviewer 검토를 받았다
- [ ] 새로 해결한 까다로운 오류는 MEMORY.md에 기록했다
- [ ] 요구사항이 바뀌었으면 requirements.md와 requirements.ko.md를 함께 고쳤다

머지 후에는 verifier가 `main`에서 다시 검증하고, 결과를 이 PR에 댓글과 라벨(`verified` / `verify-failed`)로 남깁니다.
