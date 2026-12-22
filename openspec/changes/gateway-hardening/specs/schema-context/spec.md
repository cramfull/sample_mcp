## MODIFIED Requirements

### Requirement: 메타데이터 캐시
게이트웨이는 메타데이터를 설정한 TTL 동안 캐시해야 하고(MUST), TTL이 지나면 뒷단에서 다시 읽어야 한다(MUST). DB가 쿼리를 거부하면 그 쿼리가 참조한 테이블의 해당 사용자 캐시를 비워야 한다(MUST). 그래야 다음 `describe_table`이 바뀐 스키마를 읽는다.

#### Scenario: TTL 안의 재조회
- **WHEN** TTL 안에 같은 테이블을 다시 설명한다
- **THEN** 뒷단을 다시 호출하지 않는다

#### Scenario: DB 오류 뒤 재조회
- **WHEN** `run_query`가 DB 오류로 실패한 뒤, 같은 사용자가 TTL 안에 그 테이블을 다시 설명한다
- **THEN** 뒷단에서 메타데이터를 다시 읽는다
