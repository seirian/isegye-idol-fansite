# 운영자 DB 대조 시험과 무인 한 회차 시험의 경계

2026-12-08 20:00 KST TOP100/HOT100을 공식 멜론 응답에서 검증한 [독립 수집 48050125551](https://github.com/seirian/isegye-idol-fansite/actions/runs/48050125551)은 GitHub에서 실행했다. 인아워넷 웹 PHP에서 수집한 것이 아니며, 아래 수동 경로의 성공 역시 호스트에서 무인 배치가 동작했다는 증거가 아니다.

## 기존 `seirian` 계정으로 한 번 확인할 사항

- 사전에 설치 표식을 확인한 시험 테이블(`isegye_melon_trial_attempt`, `isegye_melon_trial_capture`)만 대상으로 한다. 설치 SQL 재실행이나 계정·권한 변경 불필요. 기존 정기·복구 배치 및 사이트는 변경하지 않는다.
- 원본 HTML을 포함한 SQL은 공개 GitHub 파일·이슈·로그에 올리지 않는다. 확인한 20:00 회차의 전용 파일을 배포 담당자에게 비공개 전달한다. `one_click_control.package`는 확인된 원본에 회차별 저장과 동일 회차 재확인 두 번을 감싸는 포장일 뿐, 원본 시각을 변경하거나 지나간 회차를 새로 수집하지 않는다.
- phpMyAdmin에서 `seirian` 선택 → 가져오기 → `melon-20261208-2000-inour-test.sql` **한 번만**. 마지막 결과의 `first_import`, `second_import`, `idempotent_readback`을 확인한다. 신규: `saved / already_saved / PASS`. 이미 같은 바이트가 있으면 `already_saved / already_saved / PASS`. 앞서 확인한 설치 표식·DB·회차·양쪽 원본 해시가 맞지 않으면 기존 부분 기록을 덮어쓰지 않는다. 오류가 있으면 삭제/초기화하지 않고 기존 데이터를 독립적으로 대조한다. 성공 화면에는 원본 HTML·DB 비밀번호·서버 비공개 설정을 포함시키지 않는다.
- 실제 새 DB 연결에서 독립 확인할 때는 같은 슬롯과 `source_sha`, `ranks_sha`의 기대값, 원본/순위 바이트 재해시, 한 회차 2건과 차트당 100곡 조건을 확인한다. 개인 계정 비밀번호를 웹 코드나 ChatGPT, GitHub 댓글에 입력하지 않는다.

## 별도 완료 기준

1. **모듈 실측:** 정확한 현재 main 릴리스에 대한 `/ops/melon-trial/runtime_check.php`의 HTTPS 200, cURL·DOM·PDO MySQL 모두 true. 무자격·키 폐기 뒤 접근 차단, 임시 grant 부재와 공통 잠금 반납까지 확인한다. 이것만으로 멜론 연결이나 DB 쓰기를 인정하지 않는다.
2. **무인 수집:** 기존 소유자 계정을 수집 웹 PHP에 넣지 않는다. 허용된 두 테이블 범위의 런타임 DB 연결 및 승인된 게이트웨이 수집 경로, 단일 예정 회차/호출 키가 준비된 경우에만 외부 예약 호출한다. 운영자 DB 대조 시험이 사용한 20:00 회차가 아닌 새 회차를 시험한다. 네트워크 요청 전에 시도 기록, 원본 100곡씩 검증, 동일 요청 재전달에서 재수집/재기록 없음과 별도 DB 세션 재조회를 확인한다.
3. **지속 시험:** 무인 회차의 근거가 있어야 72시간의 회차를 사전 등록한다. UI 게시/기존 배치 일괄 중지는 별도 운영 인계 기준을 충족해야 한다. 시험만 성공했다는 이유로 전환하지 않는다.

SQL의 첫 입력/재입력/오류 보존은 [MariaDB 10.6.22 실행](https://github.com/seirian/isegye-idol-fansite/actions/runs/48051135112), 별도 DB 재조회 검사는 [7건 검증](https://github.com/seirian/isegye-idol-fansite/actions/runs/48048853812)에서 확인했다. SQL 파일의 실행 결과가 없으면 실서버 DB는 미확인으로 표시한다.
