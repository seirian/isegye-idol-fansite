# R-05 역사 관측점 별도 게시 — 검토 후보

## 범위와 별도 승인

실패 실행 49258105181/1에서 실제 검증·후보에 보존된 6시간×24곡×2차트=288점만 대상으로 한다. 전체 원본 6 ZIP의 run/attempt, artifact ID, 크기, 해시, 원본 시각, 24개 곡·앨범 ID를 `catalog/album-history-repair-20261214.json`에 고정한다. #106의 다른 과거 공백은 범위 밖이며 순위를 생성하지 않는다. 6개 원본 전체 100순위 검증 후에만 out을 인정한다. 실제 자료시각과 운영 게시 시각은 서로 다르다.

이 PR은 **검토 후보**다. 신규 역사 전용 writer의 main 병합 및 실제 실행은 별도 승인·최신 검증 이후에만 가능하다. 기존 #203의 오류 대응 후보와는 별도 변경이다. 과거 실패 실행, 이전 72시간 시험, 중지된 자동화, 기존 앨범 cron을 재가동하지 않는다. 현재 latest health gate 및 `album_runtime.publish`는 변경하지 않는다.

## 설계

- 새 수집이나 광범위 artifact 목록 조회 없이 정확한 6 run/attempt의 완료 성공·같은 저장소/main·workflow·commit·artifact 이름/ID·완전한 run별 목록·ZIP 크기/해시를 확인한다. 실제 보존 30일 이내의 핀 고정 자료만 검증하며 과거 원본을 현재 시각으로 재표기하지 않는다. 기존 capture 검증은 해당 원래 checkedAt에 대해 그대로 수행하고, 별도 현재 시간/보존 경계와 원래 run 시간 바인딩을 확인한다.
- 원본 6개는 원래 출처에서 재검증하며 미확인 원본이나 만료/손상/중복은 차단한다. SFTP 비밀은 자료 준비 단계에 주지 않고 Actions 토큰은 원격 단계에 주지 않는다.
- 실제 운영 feed를 읽어 catalog와 24개 곡/앨범 ID, 양쪽 history alias 일치, 중복 및 용량을 검사한다. 기존 ranked/out은 그대로 보존하고 충돌이 하나라도 있으면 적용 불가다. 정확한 error placeholder만 대체할 수 있다. 원래 배열을 삭제/용량 맞춤 절삭하지 않는다. 288 대상 외에는 변경 금지. 원래 generatedAt, publication, collectionHealth, domesticCharts, provider/metadata/표지 및 기존 backup 불변. 따라서 최신 전체 수집 성공으로 표시하지 않는다.
- 수동 전용 workflow는 기존 production environment와 `isegye-inour-production` 공통 queue를 사용한다. 기본 audit는 읽기 전용, 새 main 첫 attempt만 허용, pause/야간 존중. 실제 source/fixture 검증 및 UI에 보이는 날짜 의미도 확인할 필요가 있다.
- audit는 실제 before/after SHA와 기존 보호 파일(공용 보호 경로, 사이트 소유자, release/router, 기존 previous.json, 참조 자산) 및 변경점을 기록하고 **해시·검증 보고서만** 불변 artifact로 남긴다. 공개 저장소의 Actions에 운영 피드 원문을 새로 업로드하지 않는다. 충돌 또는 변경 없음은 ready가 아니다. 계정 저장소 읽기/쓰기 없음.
- apply는 별도 명시적 승인된 audit artifact ID 및 ZIP SHA-256이 모두 필요하다. audit가 정확한 같은 main commit/완료 성공 첫 attempt/같은 workflow 및 24시간 이내여야 한다. 원본을 다시 검증하고 원격에서 동일 후보 재계산, 기존 소유 잠금이 없을 때만 새로운 자기 잠금 생성, 잠금 아래 동일 base 재확인, CAS 원자 교체, 동일 bytes/보호 경로/기존 backup/자산 재조회 및 자기 잠금 반환. 예상과 다른 원격 쓰기 결과는 자동 재실행하지 않고 확인 가능한 자기 후보만 롤백하며 불명확한 잠금은 보존한다.
- 원래 current는 실제 apply 승인 후 자기 잠금 아래 기존 0700 디렉터리의 고정 사고 번호 및 before SHA 기반 비공개(0600) 롤백 파일에 보존하고 재조회한다. 기존 파일과 바이트가 다르면 중단하며 기존 previous.json은 덮어쓰지 않는다. 신규 current는 전용 임시 파일의 0600 권한과 바이트를 확인한 후 기존 CAS/posix_rename 방식으로 원자 교체한다. 불명확한 백업·임시 파일·잠금은 보존한다. 실제 적용 후 최신 수집과 별도 `history_published_and_verified` 증거를 검증한다. 이후 전체 수집에서 복구 기록 보존 및 실제 화면 확인이 후속 관문이다.

## 검증 및 운영 적용 관문

`python -m unittest discover -s tests -p 'test_album_history_repair.py' -v`와 전체 CI. 만료/위조/충돌/identity 변경/보호 파일 변경/기존 잠금/불명확 write/재실행 방지 및 rollback/readback 회귀를 보강하고, 원래 6 ZIP과 후보 288점 대조 결과를 보존한다. PR 검증은 합성 원격 객체에서만 수행한다. 별도 승인 전 운영 workflow를 main에 넣거나 dispatch하지 않는다. 승인 이후도 먼저 audit 1회, 정확한 audit 산출물 및 증거 검토 후 별도 apply 1회; 중복/실패 자동 재실행 없음.

추가 안전 경계: feed 디렉터리 0700, 기존 current/previous/owner 및 참조 자산 0600을 먼저 확인하며 임의 권한 보정을 하지 않는다. 게시 실패 시 단계/잠금 취득·반환/읽기 검증/롤백 상태를 구분한다. 기존 UI의 동일 generatedAt 수용 및 오래된 출처 표시 유지 회귀를 추가했으며, 기존 hourlyCoverage는 당시 보고서를 보존하므로 최신 공백 계산과 표시의 후속 실서버 검증이 별도로 필요하다.

## #203 병합 후 통합 및 2차 안전 검토

- #203 병합 main cd13dfabbf529cc19ee8b2014cde9e66ed7e1193을 #204 검토 브랜치에 통합한다. #203의 6개 변경 파일과 역사 게시의 6개 파일은 서로 충돌하지 않으며 기존 운영 cron/권한/정상 게시 gate는 불변이다.
- 공개 저장소 확인에 따라 audit schema v2는 report 단일 ZIP을 요구한다. 승인할 정확한 before/candidate/manifest 해시 및 현재 운영 자료로 후보를 다시 생성해 비교한다. 실제 apply의 원본 보존은 승인 후 서버 내부에만 수행한다. 신규 보관 파일은 임의 삭제하지 않으며 장기 보관/용량은 실제 감사 이후 별도 판단한다.
- 준비 실패도 비밀 원문 없이 단계/오류 유형을 기록하고, 원격 접속 직전과 게시 직전에 공개 고정 저장소 API로 main SHA를 확인한다(토큰을 원격 단계에 전달하지 않음). 백업 및 전송 상태가 불명확하면 재실행/강제 해제하지 않는다. 외부 ref 변경과 원격 CAS 사이에 분산 트랜잭션을 보장하는 것은 아니므로 동일 시점에 다른 운영 변경을 하지 않는다.
- #204 기존 CI와 6개 원본/288점 대조는 통과했지만 이번 통합 및 보완 head는 새 CI가 필요하다. 실제 운영 감사/게시, 원격 권한 및 저장 공간, 동일 UI 최신성/공백 표시 및 복구 후 전체 갱신의 유지 여부는 아직 미검증. Draft 및 별도 승인 관문을 유지한다.
- 최종 활성화 직전에도 main/허용 시간/자기 잠금/정확한 router 해시·release·이전 backup 및 새 비공개 rollback 원본을 확인한다. 임시 0600 파일을 만든 뒤 guard와 기존 current CAS가 성공해야 rename할 수 있다. 롤백도 자기 잠금과 동일 router·backup을 다시 확인하며, 불명확한 임시 파일이 남아 있으면 임의 삭제·재실행하지 않는다. 변경된 보호 경로나 승인 상태로 게시하지 않는 회귀를 추가했다.

## R-05 인증 전 SSH 장애 대응 — Windows 운영자 PC 경로 (검토 후보)

실패 실행 49315486226/1은 SSH banner EOF 두 차례, 실제 쓰기 전 실패였다. 사용자 SSH/SFTP로 current/previous SHA-256 일치, 세 잠금 및 예상 신규 backup 부재를 확인했다. 원격 원본은 정상이나 Actions 경로의 장애 원인은 미확정이다. 본 후보는 정상 확인된 사용자 PC 경로를 이용하는 별도 수동 운영 절차이며 연결 장애가 해소됐다고 판정하지 않는다.

- 기존 `album-history-repair.yml`의 공통 `isegye-inour-production` concurrency를 재사용한다. 기존 audit/apply job은 불변 경계, 새 local-audit/local-apply 입력은 **SFTP secret 없는** 별도 job만 실행한다. 동일 production environment, exact main, 첫 attempt, pause 및 허용시간을 검증한 뒤 15분짜리 고정 queue hold 및 SHA로 식별 가능한 permit ZIP 하나를 발행한다. 신규 예약/cron/자동 재실행 없음. 대기 비용은 각 수동 예약당 최대 15분이며 정기 작업으로 등록하지 않는다.
- 운영자가 별도 승인한 main을 새 clean checkout, 실제 main push CI 성공, gh 로그인, 저장소/production pause 변수 전체 조회, exact reservation run/attempt/job/hold step 및 permit artifact 검사, 활성/대기 전체 목록에 해당 예약만 존재하는 것을 확인한다. 다른 작업(읽기 전용 포함)이 있으면 보수적으로 중단한다. 사용자 PC에서 비밀번호를 getpass로 입력(출력/인자/환경/저장 금지). GitHub 토큰은 고정 GitHub API GET 전용, SFTP에는 전달하지 않는다. `GITHUB_*` 가짜 실행 환경 설정이나 기존 main-only 검사 우회는 없다.
- 먼저 별도 local-audit 예약에서 실제 원격 읽기 전용 감사(쓰기 인터페이스 없는 adapter)를 실행하고 local report SHA를 보존한다. 실제 게시 승인은 이 보고서의 정확한 SHA-256에 대해 별도 제공하며, 새로운 local-apply 예약의 audit_digest에 입력한다. 기존 실패한 apply 및 기존 Actions 감사의 승인을 로컬 쓰기 승인으로 전용하지 않는다. local audit reservation의 정상 종료 및 report clock/24h/같은 main을 확인한다. 두 경로는 예약 ID도 달라야 한다.
- local-apply는 #204의 원본 ZIP 재검증, 실제 before/candidate/보호 경로 evidence 일치, 기존 최신성/계정 경계를 재사용한다. 기존 global `.deploy-lock`을 실제 local identity/purpose로 독점 취득하고 그 안에서 기존 `.albums-feed/.lock`을 취득한다. production fence가 없는 기존 호출의 검사는 그대로 유지하며, 소유 local HeldLock의 정확한 owner bytes를 재확인할 때만 별도 history 호출이 진행된다. 원격의 consumed marker(예약 ID와 승인 digest) 및 로컬 exclusive journal로 단일 사용을 제한. 해당 marker는 apply 승인 후에만 생성하고 삭제하지 않는다.
- #204의 백업/0600 staging/CAS/posix_rename/재조회/롤백/album lock 반환을 그대로 재사용한다. rename 직전 살아 있는 예약/main/pauses/다른 실행 부재 및 자기 잠금 재확인. album lock 반환 후 global fence 안에서 후보 해시/보호 경로 재조회하고 global lock도 정상 반환됐을 때만 완료. 예약 상실/시간 예산/불명확 결과/실패 시 global fence 보존, 자동 회수 금지(일반 Actions owner 복구와 다른 local owner). 수동 운영자 작업과 다른 외부 writer는 동시에 수행하지 않는다. 분산 트랜잭션/외부 비협조 writer를 제어하는 절대적 보장은 아니다. 실제 호스팅의 quota, 원격 fence 및 rename 지원, Windows 인증/로컬 경로와 통합 검증은 별도 필요하다.
- 로컬 실행은 Windows의 허용시간 및 10분 시작 여유, 60초 종료 여유를 검사하고 remote 호출마다 남은 시간을 확인한다. 시간 초과/강제 종료 이후 임의 삭제하지 않는다. journal은 LOCALAPPDATA 아래 별도 예약 ID 디렉터리에 report와 원본 공개 capture ZIP만 보존한다. gated feed 원문/비밀/잠금 token을 출력·업로드하지 않는다. 원격 게시 전 별도 승인 필요.
- 운영자가 검토 후 정확한 병합 SHA와 main CI ID로 신규 수동 예약을 실행할 때만 `python -B scripts/album_history_local.py audit --expected-main <sha> --ci-run <id> --reservation <run-id>`를 사용할 수 있다. 별도 승인 전 apply 명령을 실행하지 않는다. Python 3.11+ (기존 pinned beautifulsoup4==4.14.3, pillow==11.3.0, paramiko==5.0.0, PyYAML==6.0.3), Git/gh가 필요하다. 새 clean clone 사용, 가상환경과 report는 checkout 외부에 유지. 예약이 완료됐거나 실패했으면 같은 예약을 재실행하지 않는다.
- 합성 remote 및 API tests만 실행하는 PR 검증 범위. 현재 실제 운영 감사/게시/예약 활성화 없음. 사용자 승인 및 최신 CI 통과 이전 main 병합 금지.

추가 안전 경계: Windows clean checkout의 CRLF 변환/로컬 소스 변경을 탐지하기 위해 scripts의 Python 파일과 고정 manifest 실제 bytes를 Git tree blob SHA와 대조한다. 새 clone에는 core.autocrlf=false를 사용한다. getpass의 입력 에코 fallback은 거부한다. root fence 취득 직전과 예약 소비 marker 직전의 최신 예약 확인, 정확한 local owner/commit/ref/권한(0700/0600) 재검증을 추가했다. 기존 normal Actions 경로는 여전히 root lock 존재만으로 중단한다. 
