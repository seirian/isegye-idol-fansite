# 멜론 1회차 호스팅 시험 — 운영 피드와 분리

운영 게시자·라우팅·cron·기존 배치·복구 정책은 수정하지 않는다. 72시간 시험이 아니다. 호스팅 실증과 CI 결과를 별도로 기록한다. 실환경 연결 전에는 다른 프로젝트의 DB나 SFTP 암호를 재사용하지 않는다.

## 1. 시험 DB와 호출 키

phpMyAdmin에 로그인할 수 있다는 사실은 PHP 프로그램에 DB 접속이 설정됐다는 뜻이 아니다. 기존 계정으로 소유한 빈 시험 DB를 사용한다. 이름은 `melon_trial` 또는 `계정명_melon_trial`이다. 다른 DB에 설치하지 않는다. phpMyAdmin에서 선택한 시험 DB에만 `schema.sql`을 1회 실행한다. PHP용 DB 자격 증명은 이 두 테이블에서 SELECT/INSERT만 가능한 기존 시험용 연결을 우선 사용한다. 새 호스팅 권한·공개 DB 포트·Docker·crontab 불필요. 격리된 DB가 없거나 현재 권한으로 안전한 구분이 불가능하면 설치 보류. SQL 파일은 테이블을 덮어쓰지 않는다.

서버에서만 읽히는 환경 변수 또는 **문서 루트 밖의 웹에서 접근할 수 없는 비공개 설정**을 사용한다. 파일로 주입하는 경우 권한을 제한하고 웹서버의 승인된 로딩 방식을 사용한다. 실제 값은 채팅·Git·이슈·로그·URL에 남기지 않는다. `MELON_TRIAL_DB`(시험 DB명), `MELON_TRIAL_SOCKET`(예: 서버에서 확인한 실제 `@@socket` 절대 경로), `MELON_TRIAL_USER`, `MELON_TRIAL_PASSWORD`, `MELON_TRIAL_TOKEN`(무작위 32바이트를 소문자 hex 64자리로 표현), `MELON_TRIAL_SLOT`(KST 미래 정시의 Unix epoch 초). PHP에는 cURL, DOM, PDO MySQL이 필요하다. 요청자는 DB/SSH 정보가 아닌 **해당 회차 전용 호출 키만** 안전한 자기 secret 입력에 보관한다. 권한이 좁은 DB 사용자 생성이 불가하면 기존 광범위한 운영 관리자 자격 증명으로 대체하지 않는다.

## 2. 별도 HTTPS 경로

승인된 이세돌 전용 배포 경로와 공통 잠금·지문·소유권 검증 절차로 `/ops/melon-trial/index.php`에 `index.php` 하나만 설치한다. 실제 웹루트가 그 경로를 허용하는지 먼저 확인한다. 운영 공통 `.htaccess`, 계정·릴리스 포인터·배치 화면을 수정하거나 잠금을 강제로 풀지 않는다. 이미 같은 경로가 있거나 소유권이 다르면 중단한다. 호스팅이 Authorization 헤더를 PHP에 전달하지 않을 때 URL 키/약한 인증으로 대체하지 않는다. 앱이 HTTPS를 `on`으로 확인해야 한다. 웹루트에 README·SQL·DB 비밀파일이나 테스트 프로그램은 두지 않는다. 중지 상태와 다음 KST 회차를 사전 확인한 후 한 시간만 arm. 01~06시 KST는 정책상 실행 불가.

## 3. 외부 호출과 확인

검증할 회차를 먼저 고정하고, 기존에 사용 가능한 외부 스케줄러 한 곳에서 해당 시각 + 몇 분에 **한 번** `python call_host.py --slot <YYYY-MM-DDTHH:00:00+09:00> --output <새-로컬-영수증.jsonl>`을 실행한다. 자동 호출 시 외부 secret `MELON_CALLER_TOKEN`을 사용한다. 키는 URL·명령행 인자에 넣지 않는다. URL과 대상 차트는 고정이며 리디렉션을 따르지 않는다. 403 거절 확인 후 같은 인증된 요청을 두 번 보내 첫 응답의 `saved`와 두 번째의 `already_saved` 및 해시를 비교한다. 수집망 또는 DB 응답이 유실되면 같은 회차를 재무장하거나 새 키로 강행하지 않는다. 한쪽만 성공하면 그대로 보존한다. 한 회차에서 차트별 네트워크 시도는 최대 1번이다. 이 제한은 반복 호출에 의한 외부 요청 폭주를 방지하기 위한 시험 정책이다.

별도 DB 세션에서 해당 회차만 점검한다. 아래 :slot은 사전에 고정한 정시의 정수 초로 치환한다. 두 행이어야 하고 두 해시 비교가 모두 1, 개수가 각각 100인지 확인한다. `ranks_sha`는 외부 영수증과도 일치해야 한다. 필요한 경우 DB에 보관된 원 응답을 별도 승인된 파서로 해석해 곡 ID와 순위 200건을 대조한다. 원 HTML이나 전체 순위는 공개 모니터에 게시하지 않는다.

```sql
SELECT chart, COUNT(*) n FROM melon_trial_attempt WHERE slot_utc=:slot GROUP BY chart;
SELECT chart, slot_utc, stored_utc, JSON_LENGTH(CONVERT(ranks_bytes USING utf8mb4)) AS n,
       SHA2(source_bytes,256)=source_sha AS source_bytes_ok,
       SHA2(ranks_bytes,256)=ranks_sha AS ranks_ok, ranks_sha
FROM melon_trial_capture WHERE slot_utc=:slot ORDER BY chart;
```

시험 종료 시 키를 비활성화하고 시험 경로를 승인된 방식으로 닫는다. 실패 원인, 지연, 원본, 중복 전달 결과를 보존하되 원 HTML은 비공개로 한정하고 사전에 설정한 보관 기간 뒤 소유자가 정리한다. 격리 DB/경로는 자동 삭제하지 않는다. 운영에서는 아직 어떠한 게시도 승인하지 않는다.

## CI가 검증하는 것과 하지 않는 것

브랜치 전용 이벤트 하나가 TLS 로컬 서버, PHP CGI, MariaDB 10.6.22를 띄운다. 단발 타이머로 지정한 시각에 HTTPS POST를 보내고 보존된 원본을 별도 DB 클라이언트와 BeautifulSoup으로 재해석한다. 이 작업은 인아워넷 DNS·PHP 실행권한·DB 연결·외부 예약 서비스의 전달을 증명하지 않는다. fixture로 live 접속 실패를 성공으로 바꾸지 않는다. GitHub 보존 대상은 무비밀 요약과 검증된 순위 JSON이고 원 HTML·시험 비밀번호는 올리지 않는다. 인아워넷본의 모든 확인 조건이 충족되기 전에는 72시간 스케줄을 만들지 않는다.
