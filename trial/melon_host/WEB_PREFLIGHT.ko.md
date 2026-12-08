# 멜론 시험 전 웹 PHP 확인 (수집·DB 접근 없음)

SSH PATH에 php가 없어도 웹 PHP는 별도다. 2026-10-27 01:13 KST 인아워넷 [실측 로그](https://github.com/seirian/isegye-idol-fansite/actions/runs/40356877419/job/121691601841)는 PHP 8.5.12, cURL 및 PDO MySQL을 확인했다. 당시 DOM은 점검하지 않았다. 이 기록은 현재 설정을 보증하지 않는다.

이 빌드에 자동 배포·예약 호출은 없다. 이 절차의 담당자는 기존 호스팅 배포 담당자다. 비밀번호, DB 접속, DB 관리자 계정, phpinfo(), 실제 차트 요청은 필요 없다.

1. 배포 전 기존 생산 중지·공통 잠금과 이세돌 전용 경로 소유권을 확인한다. 잠금·배포가 진행 중이면 중단한다. 기존 승인된 배포 절차를 통해서만 `runtime_check.php`를 별도 시험 경로에 둔다. 예: `/ops/melon-trial/runtime_check.php`. 기존 관리자 라우트, 인증 모듈, 공통 .htaccess를 바꾸거나 직접 파일 복사로 보호를 우회하지 않는다. 허용된 경로가 아니거나 기존 파일과 충돌하면 중단한다.
2. 관리자 내부에서 생성한 무작위 32바이트(소문자 64자리 hex)의 `MELON_PREFLIGHT_TOKEN`과 현재로부터 10분 뒤의 Unix 초 `MELON_PREFLIGHT_EXPIRES`를 웹 PHP에만 적용한다. DB/SSH 비밀번호와 별개인 임시 키다. 웹루트의 설정 파일, Git, URL이나 채팅에 키를 남기지 않는다. 보호된 설정을 넣을 수 없으면 점검을 보류한다. 이 설정은 원본 수집기를 활성화하지 않는다.
3. 운영자가 같은 키를 로컬 세션 환경에만 주입하고, 정확한 HTTPS 주소에 `Authorization: Bearer <키>` 헤더로 빈 POST를 1회 보낸다. 키를 커맨드라인에 직접 입력하거나 리디렉션을 따라가지 않는다. PowerShell 예시(다른 URL로 이동하면 중단):

```powershell
$headers = @{ Authorization = "Bearer $env:MELON_PREFLIGHT_TOKEN" }
Invoke-RestMethod -Method Post -Uri 'https://isegye-idol.kr/ops/melon-trial/runtime_check.php' -Headers $headers -MaximumRedirection 0 -TimeoutSec 15
```

200과 `curl`, `dom`, `pdo_mysql` 세 항목이 모두 true여야 이 단계 통과다. 503의 false 항목은 해당 모듈/기능 미확인으로 남긴다. 404 또는 HTML 로그인 화면 등은 접근/경로/인증 미확인이며 모듈 부재로 판단하지 않는다. 응답에는 버전·서버 경로·계정·DB 정보가 없다. 점검 뒤 키를 비활성화하고 같은 배포 절차로 점검 파일만 제거 후 재접근 거부를 확인한다.

이 점검의 통과는 멜론 연결, DB 쓰기 또는 한 회차 수집 성공이 아니다. 다음 실제 시험에만 별도의 수집 키와 두 테이블 범위의 런타임 DB 연결이 필요하다. 공개 웹 코드에 phpMyAdmin 관리자 비밀번호를 넣지 않는다. 사용 가능한 DB 연결의 범위를 확정할 수 없으면 기록 시험은 진행하지 않는다.
