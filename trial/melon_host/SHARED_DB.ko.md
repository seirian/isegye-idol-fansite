# 기존 MariaDB 안에 한 회차 시험 테이블만 설치하는 별도 방식

기존 README.ko.md의 빈 전용 DB 방식은 그대로 둔다. 운영자가 특정 기존 DB 안에서 두 시험 테이블을 쓰도록 별도 승인한 경우에만 이 방식을 사용한다. DB 이름을 계정명만 보고 추정하지 않는다.

1. phpMyAdmin에서 승인된 DB를 선택하고 `SELECT DATABASE() AS db_name;`으로 정확한 대소문자와 이름을 확인한다. DB 이름이나 로그인이 불일치하면 다음 작업을 하지 않는다. 새 DB를 만들지 않는다.
2. 담당자가 `python3 trial/melon_host/shared_profile.py <승인된_DB명> <새_출력폴더>`로 설치 SQL과 해당 DB 전용 PHP를 생성한다. 접속이나 배포는 하지 않는다. phpMyAdmin에서 대상 DB를 선택한 상태로 출력된 `install.sql`만 가져온다. 이 SQL은 승인된 이름과 실제 선택 DB가 일치하지 않거나, 대상 테이블 또는 뷰 이름 중 하나라도 있으면 변경 전에 거부한다. `DROP`, `ALTER`, `CREATE DATABASE`, `GRANT`, 기존 행 변경은 수행하지 않는다. 테이블 생성 둘은 하나의 트랜잭션이 아니다. 일부만 생성되거나 다른 오류가 발생하면 삭제/재시도하지 말고 생성 상태와 오류를 확인한다.
3. 정상 시 `isegye_melon_trial_attempt`와 `isegye_melon_trial_capture`, InnoDB 엔진 및 `isegye:melon-one-slot:shared:v1` 설치 표식을 확인한다. SQL은 수집을 실행하지 않으며 테이블은 처음에 비어 있다. 그 외 테이블은 이 기능의 읽기/쓰기 대상이 아니다.
4. 실제 한 회차 호출이 필요하면 생성된 전용 `index.php`를 사용한다(원래의 전용 DB용 PHP가 아님). PHP는 설정된 DB와 접속 뒤 DATABASE()를 각각 대조하고, 두 시험 테이블의 종류/엔진/설치 표식을 확인한 뒤에만 작동한다. 런타임에는 이 두 테이블의 SELECT/INSERT만 허용된 연결을 쓴다. 관리자 계정 비밀번호를 웹 PHP에 넣거나 추가 권한을 생성하지 않는다. 제한된 연결이 준비되지 않았으면 DDL 설치와 분리하여 실호출을 보류한다.
5. HTTPS/전용 키/허용된 단일 KST 회차, 기존 중지·잠금·운영 파일 격리 요건은 원래 문서와 동일하다. 별도 재조회 SQL에서 테이블 참조는 `isegye_melon_trial_attempt`와 `isegye_melon_trial_capture`로 바꾼다. 기간 예약, 기존 배치 중지나 운영 데이터 공개 변경은 이 설치에 포함되지 않는다.
