# R-05 로컬 설치 중단 수정 — 2026-12-19

## 확인된 문제

사용자가 기존 검토용 준비 파일을 실행했을 때 `0e3460d3156b5bb23dd3d4deadb722114ac127e7` 복제는 완료됐고 `status=stopped / errorType=Stop / hostingConnection=false`로 중단됐다. 설치 코드가 구체적인 Stop 코드를 생략했으므로 사용자 PC에서 먼저 발생한 내부 예외를 로그만으로 단정하지 않는다.

해당 커밋의 Git tree를 대조해 반드시 막히는 결함을 확인했다. `catalog/videos.json`은 **9,838,365 bytes**(blob `9383ad4dde20410b04f6b8e7dd00e965ecf6c65c`)인데, `local_identity()`가 모든 소스에 8,000,000 bytes 한도의 `read_bytes()`를 적용했다. 동일 크기 합성 입력으로 `LOCAL_FILE_INVALID`를 재현했다. 인아워넷 연결이나 사용자 비밀번호 문제가 아니다.

## 수정 계약

- `git ls-tree -rlz`에서 정확한 커밋의 파일 크기와 blob SHA를 읽는다. 소스만 별도 유한 상한 128,000,000 bytes 안에서 최대 1 MiB씩 읽어 Git blob 해시를 검증한다. Git에 기록된 크기와 실제 크기가 정확히 같아야 한다.
- 소스의 부분 누락, 같은 크기 변조, 변경 중인 파일, 심볼릭 링크/junction, 더러운 checkout은 계속 거부한다. 파일을 줄이거나 정규화하거나 검사 목록에서 제외하지 않는다.
- 원격 운영 feed의 8,000,000 bytes 한도와 로컬 보고서의 100,000 bytes 한도는 변경하지 않는다.
- 설치/오프라인 검사 중단 시 고정된 허용 목록의 `errorCode`를 출력하고 설치는 `stage`도 출력한다. 임의 예외 원문/토큰/비밀번호/서버 응답은 출력하지 않는다.
- 기존 44개 정책 검사와 runtime fence 4개에 startup 회귀 12개를 추가해 PC 자체검사는 60개를 실행한다. 검사 목록과 새 테스트 파일의 Git 원본 검증도 함께 갱신한다.

## 기존 PC 실패 이후의 절차

`PR205_검토전용_준비와검사.cmd`를 그대로 다시 실행하거나 기존 clone/증거 폴더를 삭제하지 않는다. 수정 후 제공하는 `PR205_Setup_Fix.cmd`는 기존 clone의 정확한 이전 SHA, clean 상태 및 고정 저장소를 확인하고 수정 커밋만 fetch한다. 기존 Git 객체를 재사용하는 **별도 detached worktree**에서 Setup/Test만 실행한다. 기존 검토 폴더와 evidence는 보존한다. 동일 수정 worktree가 이미 있거나 소스가 변경됐으면 멈춘다.

이 단계는 설치·합성 검사이며, `prepare/audit/apply/inspect`, SFTP 접속, Actions dispatch/재실행, 실제 게시 또는 자동화 재개를 하지 않는다. Desktop Commander나 관리자 권한은 필요하지 않다. GitHub 읽기 네트워크와 최초 패키지 다운로드는 필요하다.

## 검증 범위와 잔여

수정 과정에서 기존 정책 44개 + 신규 startup 12개를 Linux에서 실행해 **56개 통과 / 실패0 / 오류0 / skip0**를 확인했다. Windows 자체검사 60개, 수정 후 전체 CI 및 실제 인아워넷 검증은 별도다. 기존 전체 CI 성공을 새 head의 결과로 전용하지 않는다. 새 source verifier는 Windows 진입 조건을 분리한 합성 Git fixture로도 검증한다.

현재 PR #205는 Draft이며 main 병합과 실제 게시 승인은 별도다. 운영 절차 본문은 `LOCAL_HISTORY_RUNBOOK.md`, 데이터·백업 보호 계약은 기존 #204를 유지한다. 이번 수정은 로컬 설치 오류만 다루며 전체 사이트/배치 로컬 전환의 완료가 아니다.
