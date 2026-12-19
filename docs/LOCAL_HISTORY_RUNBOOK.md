# R-05 개인 PC 직접 실행 절차 — Actions 예약 / Desktop Commander 불필요

2026-12-16 사용자 요구에 따른 PR #205의 변경된 실행 계약이다. 이전 `ALBUM_HISTORY_REPAIR_R05.md`의 **Windows 경로 중 local-audit/local-apply 예약, 15분 queue hold, permit ZIP, --reservation/--ci-run 절차는 폐기된 검토안**이다. #204의 288점 한정 복구·데이터 보호 계약은 유지한다. 코드 변경·이 문서 작성은 병합/실제 게시/자동화 재개의 승인이 아니다.

## 1. 무엇에 의존하고 무엇에 의존하지 않는가

| 구분 | 현재 직접 실행 경로 |
|---|---|
| 실행 주체 | 운영자가 직접 연 Windows 터미널의 Python 프로세스 |
| 인아워넷 전송 | PC → 고정 호스트 키가 검증된 기존 SFTP 경로 |
| GitHub Actions 실행 | 새 workflow 실행, 예약 job, hold, CI run 번호 입력 없음 |
| Desktop Commander / ChatGPT | 실행·지속 동작·완료 판정에 불필요. 개발 보조 도구일 뿐 |
| GitHub 저장소 | 소스 이력/정식 리뷰·병합 정책 유지. 보호 규칙을 우회하지 않음 |
| GitHub 읽기 API | **아직 필요**: 정확한 main, 저장소/production 중지 변수, 환경 보호, 활성·대기 작업 부재 확인. 최초 prepare에서 기존 6 ZIP 가져오기 |
| 설치 네트워크 | 최초 Python wheel 다운로드. 이후 동일 Python용 검증 캐시로 오프라인 설치 가능 |
| 실제 서비스 장애 | GitHub 조회 거부/장애, 인터넷·SFTP 장애, PC 절전/종료는 안전 중단 사유. 무장애·완전 오프라인 운영을 보장하지 않음 |

실행 자체는 Actions 러너 사용량과 Desktop Commander 호출 한도를 소비하지 않는다. 읽기 API 한도·인아워넷 연결 제한은 별개이며, 확인 실패를 승인으로 바꾸지 않는다. 기존 PR 자동 CI/브랜치 보호 정책을 끄지 않았고, 기존 운영 자동화도 재개하지 않는다.

범위는 **기존 6개 원본의 최대 288 역사 관측점 복구**다. 최신 전체 앨범 수집, 전체 사이트 배포, 다른 배치, 서버 내부 예약은 이번 전환 완료 범위가 아니다. 해당 배치들을 로컬로 옮길 때에는 각각 별도 원본·검증·게시 계약이 필요하다.

## 2. 현재 승인 관문

수정된 #205는 검토 후보다. 별도 병합 승인과 정식 검증 뒤에만 운영 명령을 실행한다. 병합 뒤 정확한 main SHA를 사용하며, PR head를 main으로 가장하지 않는다. 감사와 실제 게시 승인은 계속 분리한다. v1.6의 12/14 감사 및 실패한 단일 apply의 승인을 재사용하지 않는다.

production 환경에 필수 reviewer, wait timer 또는 custom protection rule이 존재하면 로컬 코드는 **중단**한다. 해당 규칙을 로컬 확인 문구로 대체하거나 admin bypass하지 않는다. branch policy만 있으면 main 허용 여부를 별도로 확인한다. 조회 권한 부족과 도구 미지원은 구별한다.

## 3. 한 번 준비할 것

운영자가 직접 연 PowerShell 또는 cmd에서 실행한다. Desktop Commander 세션 안에 게시 프로세스를 띄우지 않는다. ChatGPT 연결을 종료해도 터미널과 PC가 살아 있으면 실행 구조는 영향을 받지 않는다. PC 절전/네트워크 단절/터미널 닫기는 영향을 줄 수 있다.

기존 폴더를 덮어쓰지 않고 별도 full clone을 사용한다. core.autocrlf=false, 정확한 SHA, clean checkout을 유지한다. sparse checkout과 테스트 생성 파일이 있었던 이전 준비용 clone을 운영용으로 재사용하지 않는 것이 원칙이다.

```powershell
# 아래 SHA는 별도로 승인된 병합 main SHA로 채운다. 이 예시는 실행 승인이 아니다.
$Main = '<승인된-40자리-main-SHA>'
$Repo = Join-Path $env:LOCALAPPDATA ('IsegyeHistoryRepairLocal-source-' + $Main.Substring(0,12))
git -c core.autocrlf=false clone https://github.com/seirian/isegye-idol-fansite.git $Repo
if ($LASTEXITCODE -ne 0) { throw 'clone 실패 — 중단' }
git -C $Repo -c core.autocrlf=false checkout --detach $Main
if ($LASTEXITCODE -ne 0) { throw '정확한 SHA checkout 실패 — 중단' }
Set-Location $Repo
.\tools\local-history\Setup.cmd
if ($LASTEXITCODE -ne 0) { throw '설치 실패 — setup-records 보존 후 확인' }
.\tools\local-history\R05.cmd doctor
.\tools\local-history\Test.cmd --expected-head $Main
```

기존 Git/gh 로그인은 유지한다. `gh auth token`의 결과를 채팅이나 파일에 붙여넣지 않는다. SFTP 비밀번호는 감사/게시 시 로컬 비표시 입력으로만 받는다. 실행 인자·환경변수·소스·보고서에는 저장하지 않는다.

prepare/audit/apply/inspect는 비밀번호 입력 전 실제 PC에서 로컬 정책 및 기존 runtime-fence 회귀를 다시 실행한다. 네트워크를 차단한 테스트가 하나라도 실패하거나 원본 Git 바이트가 달라지면 중단한다. 이 제한된 회귀는 전체 프로젝트 CI나 실제 SFTP 성공을 대체하지 않는다. 테스트 로그도 self-tests 폴더에 보존한다.

Setup은 `%LOCALAPPDATA%\IsegyeHistoryRepairLocal` 안에만 전용 venv, wheel 캐시와 설치 기록을 만든다. 직접/전이 의존성 12개를 고정하고 binary wheel만 사용한다. 전역 패키지·시스템 로캘·PowerShell 실행정책·시크릿을 바꾸지 않는다. 모든 실행은 `-X utf8 -B`로 시작한다. 이전 Windows 기본 CP949 오류를 검증 완화로 숨기지 않는다.

동일 Python ABI의 캐시를 보존한 경우:

```powershell
.\tools\local-history\Setup.cmd --offline-cache '<보존한-wheel-cache-경로>'
```

캐시의 파일 목록/크기/SHA-256/요구 패키지/ABI가 다르면 중단한다. Python 자체나 Git/gh 설치 파일을 배포하는 패키지는 아니며 다른 PC/다른 Python ABI 호환성은 별도 확인한다. 이전 PC의 Python 3.14.7에서 설치했던 버전을 고정했지만 이번 수정본의 실제 Windows 재검증은 별도 필요하다.

## 4. 원본 보존 → 감사 → 별도 승인 → 게시

`prepare`는 과거 6개 고정 artifact를 읽기 전용 API로 한 번 가져온다. 최신 자료를 재수집하거나 빈 회차를 만들지 않는다. run/attempt/workflow/commit/ZIP 크기·digest/원본 시각을 검증하며 새 Actions run을 만들지 않는다. 결과의 `sources` 경로를 보존한다. 원본의 기존 30일 허용 기간은 그대로 적용하므로 캐시가 있다고 무기한 게시할 수 없다.

```powershell
.\tools\local-history\R05.cmd prepare --expected-main $Main
# sources_prepared가 아니면 중단. 출력된 report와 sources 경로를 보존한다.
$Sources = '<prepare가-출력한-sources-경로>'
.\tools\local-history\R05.cmd audit --expected-main $Main --sources $Sources
```

감사는 쓰기 인터페이스가 없는 adapter로 기존 운영본/previous/보호 경로/권한/잠금을 읽고 후보를 재계산한다. `audit_ready`, `remoteWrites=false`, `lockCreated=false`, 충돌 0과 정확한 전후/원본 해시를 확인한다. 감사도 KST 01:00~06:59에는 실행하지 않는다. 시작 여유 20분 및 최대 로컬 세션 15분/종료 여유 60초를 적용한다. 이것은 Actions queue hold가 아니다.

감사 결과가 `already_present`이면 새로 게시할 점이 없는 것이며 apply 승인 자료로 쓰지 않는다. 시간·자료·main 변경, 실패, 충돌이면 새 원인 확인부터 한다. 성공 보고서를 만든 것과 실제 그래프 게시 완료는 다르다.

### 실제 게시 — 별도 승인 후에만

이 문단은 향후 운영 절차이며 이번 작업의 실행 지시가 아니다. 정확한 신규 감사 보고서 파일과 SHA-256, 용량 제한, 보호 상태를 운영자가 검토한 후 명시 승인해야 한다.

```powershell
$Audit = '<별도-승인한-신규-감사-보고서-경로>'
$AuditDigest = 'sha256:<별도-승인한-보고서의-64자리-SHA256>'
.\tools\local-history\R05.cmd apply --expected-main $Main --sources $Sources --audit-report $Audit --audit-digest $AuditDigest --approve-publish
```

실행 직전에 `APPLY sha256:...` 전체 문구를 로컬 콘솔에 입력해야 하며, 잘못된 보고서/만료/다른 main/다른 원본이면 접속·게시를 허용하지 않는다. 로컬 승인 소비 파일은 재사용을 막고, 서버의 감사 digest별 consumed marker는 다른 PC로 보고서를 복사해 다시 게시하는 것도 차단한다. 실패했다고 이 파일을 삭제하지 않는다.

동시 실행은 기존 원격 `.deploy-lock`의 원자적 획득과 `.albums-feed/.lock`으로 방어한다. 기존 owner bytes, 0700/0600, 원본·후보 동일성, 기존 #204 백업·CAS·원자적 교체·재조회·롤백 검증을 유지한다. main/중지/활성 작업은 주요 쓰기 관문에서 재확인한다. 비협조 외부 writer나 GitHub ref와 SFTP 사이의 분산 트랜잭션까지 보장하지 않으므로 동시 수동 작업을 하지 않는다.

## 5. 한도 소진, 연결 중단, 불명확한 결과

Desktop Commander가 끊기거나 한도가 소진되어도 **운영자가 연 로컬 터미널**에서 수행하는 작업은 도구 호출을 기다리지 않는다. 준비 문서와 코드는 Git 저장소/로컬에 있고, 보고서는 ChatGPT 응답이 없어도 로컬에 남는다. 도구 연결을 위해 유료 상품을 추가 구매할 필요가 있는 구조로 만들지 않는다.

작업별 UUID 디렉터리에 시작 상태와 각 원격 쓰기 전 intent를 `events.jsonl`로 fsync한다. 성공 또는 처리 가능한 실패 시 최종 JSON 및 SHA-256 파일을 남긴다. 쓰기를 시도한 뒤 `remoteWrites=false`로 되돌리지 않는다. 강제 종료로 최종 보고서가 없으면 **미완료·결과 불명확**이다.

```powershell
.\tools\local-history\R05.cmd status
# 원격 상태가 불명확할 때에는 별도 읽기 전용 재대조만 한다.
.\tools\local-history\R05.cmd inspect --expected-main $Main --audit-report $Audit --audit-digest $AuditDigest
```

`status`는 로컬 이력만 읽는다. `inspect`는 고정 SFTP 대상의 current/previous 해시와 세 잠금의 존재·owner 해시만 읽는다. 만료된 감사는 여기에서 비교 근거로만 쓸 수 있고 새 게시 승인으로 인정하지 않는다. 후보가 원격에 있어도 보호 경로 전체와 양쪽 잠금 반환을 확인한 최종 게시 성공으로 올려 쓰지 않는다.

불명확한 쓰기/예약 없는 상태에서 자동 재실행, 잠금 강제 삭제, 임시 파일 제거, consumed marker/로컬 claim 삭제는 하지 않는다. 중간 생성된 비공개 백업과 원본도 보존한다. `inspect`에는 잠금 회수·게시·롤백 기능이 없다. 현재 local owner의 안전 회수는 독립 증거와 별도 승인·검증 절차가 남아 있으며 일반 Actions 복구를 실행하지 않는다.

## 6. 완료 판정과 잔여

실제 성공은 최종 보고서의 `history_published_and_verified`, exact candidate readback, 보호 경로 불변, 비공개 원본 backup, 앨범 잠금 반환 및 production fence 반환을 모두 확인한 경우다. 단위 테스트·PR CI·코드 병합·로컬 프로세스 exit 0만으로 전체 운영 정상화라고 보고하지 않는다. 이후 실제 UI의 원래 시각/누락 표시 및 다음 전체 수집에서 기록 보존 검증도 남는다.

수정본은 격리된 정책/실패 회귀 테스트와 별도 기존 runtime-fence 회귀를 포함한다. 실제 Windows 수정본 설치/실제 SFTP 감사/호스팅 rename·권한·용량/실제 게시 검증은 수행 결과가 나올 때까지 미확인이다. 서버 cron, 기존 중지 예약, production 보호, 시크릿, 계정 DB는 이 전환에서 변경하지 않는다. T0는 설정하지 않는다.
