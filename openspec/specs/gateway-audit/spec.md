# gateway-audit Specification

## Purpose

누가 어떤 툴과 SQL을 썼는지 감사 로그로 남기고, 질문·SQL·결과를 설정한 수준으로 기록해 평가와 재사용에 씁니다.

## Requirements

### Requirement: 감사 로그
게이트웨이는 모든 툴 호출마다 시각, 사용자, 그룹, 서비스, 역할, 대화 ID, 툴, SQL, 판정, 오류 코드, 행 수, 지연 시간을 한 줄로 추가 기록해야 한다(MUST). 토큰과 비밀값은 기록하지 않아야 한다(MUST).

#### Scenario: 거부된 호출
- **WHEN** 검사에서 거부된 `run_query`가 있다
- **THEN** 감사 로그에 판정 `rejected`와 오류 코드가 남는다

### Requirement: 질의 기록 수준
게이트웨이는 서비스·역할별 기록 수준(`off`, `metadata`, `query`, `full`)에 따라 쿼리 기록을 남겨야 한다(MUST). `full`에서는 결과 일부를 민감 컬럼을 가린 뒤 저장해야 한다(MUST).

#### Scenario: off 수준
- **WHEN** 기록 수준이 `off`인 역할이 쿼리를 실행한다
- **THEN** 질의 기록은 남지 않는다(감사 로그는 남는다)

#### Scenario: full 수준의 민감 컬럼
- **WHEN** 기록 수준이 `full`이고 결과에 민감 컬럼으로 지정된 컬럼이 있다
- **THEN** 저장된 결과에서 그 컬럼 값은 가려져 있다

### Requirement: 보존 기간
기록 저장소는 보존 기간(기본 6개월)이 지난 기록을 지우는 기능을 제공해야 한다(MUST).

#### Scenario: 만료 기록 정리
- **WHEN** 보존 기간 정리를 실행한다
- **THEN** 6개월보다 오래된 기록이 지워진다
