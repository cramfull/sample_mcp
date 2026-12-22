## ADDED Requirements

### Requirement: 운영 지표
게이트웨이는 툴 호출 수(서비스, 툴, 결과, 오류 코드별)와 툴 지연 시간, 뒷단 실행 지연 시간을 모아야 한다(MUST). 지표에는 사용자 이름, SQL, 결과 값을 넣지 않아야 한다(MUST NOT). 설정으로 켠 경우에만 `/metrics`에서 Prometheus 텍스트 형식으로 내보내야 한다(MUST).

#### Scenario: 거부 코드 집계
- **WHEN** `run_query`가 `GW_PARTITION_MISSING`으로 두 번 거부된다
- **THEN** 지표의 해당 서비스·툴·`rejected`·`GW_PARTITION_MISSING` 카운터가 2 늘어난다

#### Scenario: 지표 끔
- **WHEN** 지표 엔드포인트를 켜지 않았다
- **THEN** `/metrics` 요청은 404이다
