# V3 영속 배치 구현과 72시간 격리 시험

## 현재 구현 범위

V3는 `scripts/batch_v3`의 독립 Python 서비스다. 운영 V1의 예약·수집·게시 경로를
이 코드로 자동 교체하지 않는다. 현재 실행 모드는 `shadow`와 `trial-*` 이름공간만 허용한다.
운영 SFTP 게시 어댑터와 운영 전환은 별도 검증 대상이다.

구현 내용:

- PostgreSQL 작업 큐·요청·시도·단계별 원장. 상태와 감사 이벤트를 같은 트랜잭션으로 기록한다.
- 시험 전에 고정한 `[T0,T1)`의 예정 회차를 모두 등록·봉인한다. 처음 성공한 시각을 T0로 쓰지 않는다.
- 작업 식별자와 코드 버전을 분리하고, 같은 식별자에 다른 요청을 넣으면 거부한다.
- 짧은 행 잠금, `SKIP LOCKED`, 시도별 소유자·세대·lease 및 전체 증가 fence를 사용한다.
- 3회 시도 한도, 최소 15분 재시도 간격, 배치별 rolling 1시간 재시도 2회 제한을 유지한다.
- 현재 시간대 원본은 차트별로 저장한다. 게시가 실패해도 원본을 지우지 않는다.
- 원본/후보는 해시를 포함한 시간대 경로에 불변 저장하고 디스크 fsync를 수행한다.
- 격리 게시기는 소유 경로, 이전 해시, fence, 출처 시각, 실행 기한을 확인한 뒤 포인터를 전환한다.
- 게시 응답 유실은 `publication_unknown`으로 남기고, 같은 명령과 실제 바이트를 확인해 해결한다.
- 서로 다른 프로세스에서 소스 수집을 실행하며, 운영·DB·GitHub 자격 증명을 수집기에 전달하지 않는다.
- 실패와 초기 미실행, 중지, 과거 시도, 늦은 확인을 보고서에 보존한다.

## 실행 환경 선행 조건

2026-12-01 조사에서 이세돌 전용 상시 Python/컨테이너 호스트와 PostgreSQL 위치는
확인되지 않았다. 연결된 다른 프로젝트의 DB를 재사용하지 않았으며 새 유료 서비스를 만들지 않았다.
이 조건이 해결되기 전에는 72시간 실시간 시험을 시작했다고 보고할 수 없다.

필요한 환경:

1. 감독 프로세스가 재시작하는 전용 Linux 워커. 외부 공개 소스와 전용 DB에 접근할 수 있어야 한다.
2. 재시작·재부팅 후 유지되는 PostgreSQL과 원본/게시 증거 볼륨.
3. 실제 호스트·볼륨·감독 방식을 기록한 `deployment.json`.
4. 전체 소스 시험 시 승인된 Naver/YouTube API 설정과 Playwright Chromium 설치.
5. 별도 장애 감시 위치와 DB/원본 백업·복원 절차. 같은 VM에 둔 구성은 VM 전체 장애에 독립적이지 않다.

개발용 scratch, 임시 디렉터리, GitHub Actions 실행기는 CLI의 72시간 시험 시작 경로에서 거부된다.
CI에서 실제 PostgreSQL과 파일시스템을 검증하는 일은 실시간 72시간 시험과 구분한다.
`deployment.json`은 운영자의 설치 확인 기록이며 고가용성 보증서가 아니다.

## 작업별 어댑터

| 작업 | 실제 신규 실행 | 성공 판정과 한계 |
|---|---|---|
| 멜론 | TOP100/HOT100 독립 공개 요청 | 실제 같은 시각·물리적 100행·고유 곡/순위 검증. 다음 시간 자료를 이전 시간으로 바꾸지 않음 |
| 앨범 | 기존 메타데이터·기록·커버 수집 | 같은 V3 회차 차트를 재사용해 중복 차트 GET을 막음. 필수 건강성·에셋 바이트 검증 필요 |
| 일정 | 승인된 공개 Cafe/Parable/Berriz 소스 | 로그인 세션 없이 새 공개 창을 확인. 필수 소스/설정 부족은 미완료 |
| 음악 | 공식 채널 신규 발견과 검토된 기록 조회 | 필수 9개 소스의 실제 수집 결과 검사. 기존 링크 감사·운영 게시는 별도 |
| 콘텐츠 | 22개 채널의 신규 메타데이터·API 보완 | 전체 기록·길이 조회를 위한 승인 API 키 필요. 최근 RSS만으로 전체 성공 처리하지 않음 |
| 놀이터 | 신규 음악/공개 참고 자료와 누적 문제 은행 | 명시적 초기 시드, 이전 V3 상태, 일일 한도·기존 문항 불변성 검증 |
| 주간 기록 | 새 일정·음악 자료로 주간 후보 구성 | 실제 주간 회차가 시험 창에 없으면 검증된 것으로 집계하지 않음 |
| 운영 코드 배포 | 미구현/미검증 | `unsupported`. 기존 V1 릴리스 경로는 유지. 전체 전환 적격성은 false |

앨범·놀이터는 첫 격리 실행을 명시적인 초기화로 기록하고, 이후 해시가 검증된 V3 후보의
`data.state`를 이어받는다. V1 게시본을 새로운 V3 수집 증거로 대체하지 않는다.
소스 수집 성공은 운영 게시 성공을 뜻하지 않는다. 현재 게시 영수증은
`verification_scope=isolated_filesystem`, `production_qualified=false`다.

## 호스트가 준비된 뒤 시작하는 순서

정확한 검토 커밋을 체크아웃하고 운영 자격 증명 없는 별도 구성으로 실행한다.
아래 명령은 전용 호스트에서 수행한다. T0는 미래의 정시로 지정하며, 기존 config는 덮어쓰지 않는다.

```sh
PYTHONPATH=scripts python -m batch_v3 init-config \
  --config deploy/batch-v3/trial.json \
  --start <미래의-정시-ISO8601> --scope all
```

`--scope melon`은 수집 경로를 먼저 검증하는 제한된 시험이다. 그 결과를 전체 배치 전환의
근거로 사용하지 않는다. `all`은 정기 소스 어댑터를 포함하지만 운영 코드 배포를 실행하지 않는다.

`deploy/batch-v3/deployment.example.json`을 운영자 전용 `deployment.json`으로 복사해 실제 호스트,
영속 볼륨 경로, 감독 방식을 기록한다. `.env.example`의 값은 안전한 런타임 설정으로 공급한다.
비밀번호·DSN·실제 운영자 설정은 Git에 넣지 않는다. V1의 SFTP/Google 인증 비밀값은 필요하지 않다.

이미지의 실행 사용자는 UID 10001이다. `init-config`는 기본적으로 소유자만 읽을 수 있는
파일을 만들므로, 비밀값이 없는 `trial.json`과 `deployment.json` 두 파일은 이 UID가
읽을 수 있게 소유권/그룹과 모드를 설정해야 한다. 예를 들어 전용 구성 디렉터리의 이 두
JSON만 `0644`로 설치할 수 있다. 자격 증명이 든 env 파일은 이 예외에 포함하지 않는다.
상위 디렉터리도 UID 10001의 접근을 허용해야 한다.

Docker Compose 예시:

```sh
docker compose --env-file <전용-런타임-env> -f deploy/batch-v3/compose.yml build
docker compose --env-file <전용-런타임-env> -f deploy/batch-v3/compose.yml up -d database
docker compose --env-file <전용-런타임-env> -f deploy/batch-v3/compose.yml run --rm worker preflight
docker compose --env-file <전용-런타임-env> -f deploy/batch-v3/compose.yml run --rm worker probe
docker compose --env-file <전용-런타임-env> -f deploy/batch-v3/compose.yml run --rm worker arm
docker compose --env-file <전용-런타임-env> -f deploy/batch-v3/compose.yml up -d worker
```

`preflight`는 연결과 호스트·저장소·필수 소스 설정을 확인한다. `probe`는 현재 시간대의 차트에
대해 최대 각 1회 공개 요청을 수행하며 시험 원장을 생성하지 않는다. 야간 계획 중지 중에는 읽지 않는다.
선정한 호스트의 실제 소스 접근을 확인한 뒤 `arm`으로 전체 계획을 봉인한다.
차트 전송은 승인된 호스트의 공개 DNS 주소로 직접 HTTPS 연결하며 환경의 프록시 설정을
자동 상속하지 않는다. 진단에는 프록시 변수의 존재 여부만 기록하고 주소나 자격 증명은 기록하지 않는다.
프록시를 반드시 거쳐야 하는 실행망은 별도 승인된 전송 설정을 구현·검증하기 전까지 선택하지 않는다.
`arm`은 T0보다 최소 2분 먼저 실행해야 하며 DB 시계와 워커 시계 차이도 확인한다.
실행 중 설정이나 코드가 바뀌면 기존 시험에 섞지 않고 중단/보류한다.

저장소 검사는 실제 실행 UID로 전용 검사 디렉터리를 만들고 파일·디렉터리 fsync,
원자적 교체, 재조회 및 배타적 잠금을 확인한다. 5초 안에 검사하지 못하거나 권한/쓰기 검사가
실패하면 시험을 등록하지 않는다. 검사는 자신이 만든 자료만 정리하며, 강제 종료 후 남은
검사 디렉터리나 기존 증거를 자동 삭제하지 않는다.

이미지는 배포 때 실제 digest를 기록하고 고정한다. 제공 Compose는 PostgreSQL 17 계열과
Python 3.12 계열을 사용하며 설치 라이브러리는 고정 버전이다. 같은 호스트의 DB/원본 볼륨은
72시간 엔지니어링 시험의 구성 예시이며 관리형 HA나 독립 장애 영역을 검증한 것은 아니다.

## 실행·확인·중지

```sh
PYTHONPATH=scripts python -m batch_v3 report --config <시험-config>
PYTHONPATH=scripts python -m batch_v3 pause --config <시험-config> --reason operator_check
PYTHONPATH=scripts python -m batch_v3 resume --config <시험-config> --reason verified_resolution
PYTHONPATH=scripts python -m batch_v3 stop --config <시험-config> --reason trial_finished
```

기한이 끝나면 새 수집은 중단하고 최종 상태를 계속 보존한다. 프로세스를 재시작해도 T0/T1은
변하지 않는다. 미확인 게시 명령은 같은 ID의 영수증과 실제 바이트를 대조한다.
DB 복원으로 fence가 과거로 돌아간 경우 대상의 높은 fence를 지우지 않는다.
다른 운영자의 파일, 식별되지 않은 잠금, 과거 실패는 자동 삭제하지 않는다.

## 시험 평가

멜론만 포함한 정확한 72시간 창은 144개 차트 작업을 미리 등록한다.
야간 계획 중지 36개를 구분하면 대상 차트 작업 108개, 두 차트가 모두 필요한 시간대 54개다.
회차가 실행되지 않았거나 조회 결과에서 빠져도 이 분모는 줄지 않는다.

`report.json`에는 고정 기간, 계획 해시, 코드 버전, 예정/미실행/실패/복구/게시 미확인,
회차별 마감 준수, 이전 실패 시도, 미검증 대상을 기록한다. 시험이 끝나기 전에는
`isolatedTrialPassed`를 true로 만들 수 없다. 전체 대상과 실제 운영 게시·주간·복원 시험이
완료되기 전에는 `readyForCutover`가 false다. 이 구현은 자동 전환을 수행하지 않는다.

시험 완료 판정은 다음 실제 증거를 함께 검토한다.

- 54개 대상 시간대의 원본 확보와 격리 게시 재확인.
- 중복 활성화, 오래된 소유자 게시, 자료 시각 역행, 허위 완료 0건.
- 원인과 조치가 없는 미확인 결과 0건.
- 같은 시간대 V1과의 완전성·지연·원본 요청량 비교. V1이 실패해도 V3 분모에서 제외하지 않는다.
- 주간 회차, 운영 대상 게시, 복귀, DB/원본 복원의 별도 검증.

현재 보고서는 V3 원장 결과를 계산한다. V1의 권한 있는 게시 증거 수집 및 운영 SFTP 비교는
별도 연결 검증이 필요하며, 비교하지 않은 결과를 자동 비교 완료로 표시하지 않는다.

## 개발 검증

```sh
python -m pip install -r deploy/batch-v3/requirements.txt
TEST_BATCH_V3_DSN=<격리-PostgreSQL-연결> python -m unittest discover -s tests -p 'test_batch_v3_*.py' -v
```

DB 환경 변수가 없으면 PostgreSQL 통합 검증은 명시적으로 건너뛴다. 이 경우 통합 검증 완료라고
보고하지 않는다. 전용 CI는 실제 PostgreSQL 서비스로 이를 실행한다. 소스 어댑터 테스트의 외부
통신 경계는 고정 fixture를 사용하며 실시간 수집 성공을 의미하지 않는다.
일회성 source-preflight 워크플로는 새 수집기의 실제 공개 요청만 진단하고 72시간 시험을 시작하지 않는다.

운영 최소 수정(P0)은 PR #168이며, V3 런타임과 독립적으로 날짜 의존 테스트 및 실패 기록·복구
회로를 수정했다. 운영 데이터의 역행 방지, 계정 접근 제어, SFTP 경로 격리는 유지한다.
