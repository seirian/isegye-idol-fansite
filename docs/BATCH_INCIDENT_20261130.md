# 2026-11-30 멜론 관측 공백과 외부 복구 보류

## 확인한 장애

사용자 화면에서 11월 30일 KST 13:00~19:00 멜론 TOP100/HOT100 관측이 비어 있었다.
GitHub 저장소 실행을 `2026-11-30T04:00:00Z..2026-11-30T11:52:00Z` 고정 범위로
조회한 결과 전체 4건이며 모두 관리자 모니터링 또는 수동요청 처리기였다. 해당
범위에는 멜론 캡처·앨범 게시·복구 controller 실행이 없었다. 저장소 전체 첫
페이지의 일부만 보고 부재를 추정한 것이 아니다.

이는 관측 화면만 잘못 칠해진 문제나 생산 쓰기 잠금 대기만으로 설명되지 않는다.
예약 이벤트가 왜 생성되지 않았는지 GitHub 내부 원인은 확인되지 않았다.

## 실제 시각과 증거 (KST)

| 시각 | 사실 | 실행 |
| --- | --- | --- |
| 12:16:20 | gate의 controller POST가 HTTP 500, `request_unknown` | [46218379279/15](https://github.com/seirian/isegye-idol-fansite/actions/runs/46218379279/attempts/15) |
| 12:18:09 | 12시 앨범 게시 및 원본 재조회 성공 | [46345810804](https://github.com/seirian/isegye-idol-fansite/actions/runs/46345810804) |
| 12:42:43 | 같은 12시 원문 두 차트의 독립 캡처 성공 | [46348744363](https://github.com/seirian/isegye-idol-fansite/actions/runs/46348744363) |
| 12:45:19 | 별도 schedule controller가 전체 8개 대상 완전 검사 | [46349005039](https://github.com/seirian/isegye-idol-fansite/actions/runs/46349005039) |
| 13:00~20:52 | 조회 범위 내 캡처·앨범·controller 신규 실행 없음 | 고정 구간 total_count=4, 모두 다른 workflow |
| 19:39:40 | 관리자 모니터링 게시 검증, 수집 배치 복구와 별개 | [46401697027](https://github.com/seirian/isegye-idol-fansite/actions/runs/46401697027) |

12:16 gate는 317/317 실행을 완전 조회하고 직전 재검사를 통과했다. API는 17/80회,
응답 rate limit remaining은 4,999/5,000이었다. 이 사건은 조회 상한 소진이 아니다.
HTTP 500은 원래 요청이 접수되지 않았다는 증거가 아니므로 무조건 재전송하지 않은
처리 자체는 적절했다.

그러나 외부 점검은 이후 수행된 controller를 `workflow_dispatch` 이벤트가 아니라는
이유로 인정하지 못했다. `pendingGate`는 20:40 점검까지 남아 새 회차의 복구를 계속
차단했다. 원래 문서가 허용한 후속 controller 대조 경로를 전송 결과 확인과
혼동한 것이 자동 복구의 교착 원인이다.

## 원본 후속 검사 증거

- run 46349005039, attempt 1, 동일 저장소 main, SHA
  `ee661c2d72cebd4bf0fa6e76acbcd120cb256045`.
- artifact 15345153039, `batch-watchdog-46349005039-1`, 1,763 bytes.
- API digest와 다운로드 ZIP SHA-256:
  `bb1075151e00c421a6214fc92d34bf89787b7fc3785b185911bb6ff27f042303`.
- apply 검사 시각 `2026-11-30T03:45:19.850829+00:00`, 전체 8개 이력 `complete=true`.
- 당시 수집 관련 7개는 healthy, production은 실제 실행 46346631500을 active로
  인지했다. 이것은 전부 게시 완료라는 의미가 아니다.

이 증거는 원래 POST 전달 결과를 밝히지 않는다. 원래 요청 목적이었던 전체 복구
검사가 이후 실제 수행되었음을 입증한다. 과거 검사는 현재 회차의 상태를 보증하지
않으며, 새 요청은 기존 gate의 최신 안전 검사를 다시 통과해야 한다.

## 수정 범위

미확인 전송 이력은 보존하면서 검증된 후속 controller에 의한 목적 충족을 별도
상태로 다룬다. 읽기 전용 검증기와 회귀 검사, 외부 점검 문서를 추가하고 기존
정기 자동화에도 같은 판단 계약을 적용한다. 현재 실행의 main·중지·완전 이력·
5분 유예·15분 cooldown·시간당 2회 상한·공통 쓰기 잠금은 유지한다.

멜론 미관측 시간을 현재 순위로 채우지 않는다. 현재 검증된 공식 조회 경로는 원문에
표시된 현재 시간만 수집하므로, 과거 원본 증거가 없는 공백의 복구를 주장하지 않는다.
GitHub cron의 정각 보장은 이 변경의 효과에 포함되지 않는다.

## 운영 검증

코드 병합/테스트와 현재 회차의 실제 수집·게시·원본 재조회 결과를 별도로 기록한다.
새 gate 요청 수락만으로 복구 완료라고 판단하지 않는다.

### 현장 복구 경로

- 기존 자동화의 미확인 원본은 `resolvedUnknownGates`에 원래 HTTP 오류·unconfirmed와
  후속 검사 증거를 함께 보존했다. 일정·활성 상태는 변경하지 않았다.
- 20:57에 검증된 최신 gate [46346641151/2](https://github.com/seirian/isegye-idol-fansite/actions/runs/46346641151/attempts/2)를 한 번 요청했다.
  321/321 전체 이력과 직전 재검사를 통과해 20:58:04에 controller를 요청했다.
- [Controller 46414103019](https://github.com/seirian/isegye-idol-fansite/actions/runs/46414103019)는
  필요한 캡처·앨범·공지 3개만 요청했으며 나머지 5개는 healthy로 확인했다.
- [Capture 46414157271](https://github.com/seirian/isegye-idol-fansite/actions/runs/46414157271)는
  20:58:41에 실제 20시 TOP100/HOT100 두 차트를 수집했다. artifact 15376236683의
  1,751 bytes 원본 ZIP SHA-256은
  `7413521cc1cf33725d653bed9eb6ba72428c8c53decdbed0adf1fca3aee30147`로 API digest와 일치했다.
- 원래 12:16/12:45 두 원본 ZIP을 새 검증기에 입력해 목적 충족을 재현했다.
  기존 watchdog 회귀 179개와 목적 충족 검증 회귀 21개, 총 200개가 통과했다.

앨범·공지의 게시 및 재조회는 각 실행 산출물을 기준으로 별도 확인한다.
