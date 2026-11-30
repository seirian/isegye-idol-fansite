# 독립 정기 점검과 제한된 watchdog 기동

## 목적과 경계

실제 수집·게시·현재 main 배포의 최신 검증을 확인한다. GitHub 내부 예약의 지연을
관찰하는 외부 점검은 기존 시간별 일정을 유지한다. 신규 cron·토큰·서버 권한을
추가하지 않는다. 개별 배치를 외부에서 직접 실행하지 않는다.

외부 연결의 GitHub.fetch는 저장소 실행 목록을 읽을 수 있지만 워크플로 정의 경로의
목록은 지원하지 않는다(2026-11-24 실제 400 INVALID_ARGUMENT). 이는 계정 권한
부족이 아니다. URI 변형·새 토큰·접근 우회로 해결하지 않는다. 실제 실행을 허용할
완전 조회는 고정 코드 `batch_watchdog_wakeup.py`가 GitHub 내부에서 수행한다.

## 조회와 기동 순서

1. 현재 KST, main SHA, 이 문서·BATCH_RELIABILITY.md와 두 watchdog workflow의
   현재 정책을 확인한다. 정책·중지 명령은 항상 최신 지시가 우선이다.
2. 저장소 실행 목록 첫 페이지에서 `batch-watchdog-wakeup.yml`의 같은 저장소 main
   실행을 찾는다. 이는 작업 식별용이며 전역 최신 attempt·활성 부재 증명이 아니다.
   저장된 검증 실행 ID가 있으면 해당 run을 직접 읽을 수 있다. 오래된 전체 저장소
   이력을 끝까지 읽는 작업을 기본 경로로 사용하지 않는다.
3. 대상 run의 저장소·head_repository·main·경로·head SHA를 확인한다. 재실행 대상
   workflow 정의가 현재 main의 검토된 정의와 같은지 대조한다. 생성 후 30일에
   가까운 run을 계속 재사용하지 않고 기존 콘텐츠 완료로 생긴 최근 audit seed를
   사용한다. 적합한 seed가 없으면 미완료로 남긴다.
4. 조회한 기동 작업이 active면 요청하지 않는다. 최신 attempt가 15분 이내이면
   추가 요청하지 않는다. 이미 해당 회차의 검증이 충분하면 불필요한 기동을 하지
   않는다. 오래된 보고서의 active/cooldown은 현재 상태로 해석하지 않는다.
5. 필요할 때 검증된 기동 작업의 최신 attempt job ID만 `rerun_workflow_job`로 최대
   한 번 요청한다. 이 작업은 단일 job이며 Production/수집 후속 job이 없다.
   target watchdog의 활성·과거 완료 attempt·쿨다운·상한을 확정하는 최종 책임은
   기동 작업 내부의 새 전체 조회에 있다. 외부에서 부재를 추정해 개별 배치를
   실행할 수 있는 권한으로 확장하지 않는다.
6. 최신 attempt의 `batch-watchdog-wakeup-<runId>-<attempt>` 산출물 또는 판단 로그를
   확인한다. 가능한 경우 원본 ZIP의 크기·SHA-256과 provenance를 직접 검증한다.
   산출물 목록/로그만 확인한 경우 원본 해시 검증과 구분한다.
7. `dispatched`는 기존 watchdog 요청 수락이며 게시 완료가 아니다. 후속 watchdog
   보고서와 필요한 게시/배포 산출물의 실제 source/generated/published/readback 및
   main SHA를 대조한다. 진행 중이면 다음 기존 점검에서 확인한다.

## 호출 예산과 미확인 요청

한 점검의 GitHub 호출은 재시도·재실행·상태 조회를 포함하여 최대 30회다. 재실행 후
상태 조회는 최대 두 번이며, 장시간 대기나 자기 자신 즉시 재실행을 하지 않는다.
네트워크/5xx/429의 읽기 재시도는 전체 점검당 한 번만, Retry-After를 지켜 수행한다.
401/403·미지원 경로는 즉시 중단한다. 예산 부족은 검증 생략의 이유가 아니다.

기동 요청 전에는 예약의 STATE에 run/job/예정 attempt/요청 시각을 미확인으로
기록한다. STATE만 갱신할 수 있으며 자동화의 일정·활성 상태·다른 지침은 바꾸지
않는다. 다음 점검은 이 요청의 결과부터 대조한다. tool 응답이 모호하거나 기동
보고서가 `request_unknown`이면 다시 보내지 않는다. 기존 요청을 확인할 run/attempt
또는 대상 watchdog 실행을 찾기 전까지 미확인을 유지하고 변화만 보고한다.
미확인 요청을 임의 TTL 만료로 실패/미발송으로 바꾸지 않는다.

### 미확인 전송과 후속 점검의 목적 충족을 구분한다 (2026-11-30)

`request_unknown`은 원래 POST의 전달 결과이다. 이후의 모든 회차에 대한 영구 중지
명령은 아니다. 원래 전달 결과를 확인하는 경로와, 같은 점검 목적을 이미 수행한
후속 controller를 확인하는 경로를 분리한다.

- 같은 저장소 main의 정확한 `batch-watchdog.yml` 실행과 최신 attempt의 원본
  `batch-watchdog-<runId>-<attempt>` ZIP을 검증한다. artifact ID·이름·크기·SHA-256,
  run/attempt/저장소/브랜치, 실행 시각과 보고서 시각을 묶는다. 원래 run의 head SHA와
  실제 checkout하여 검토한 정책 SHA는 서로 다른 사실로 기록한다.
- 후속 실행은 완료된 apply 검사여야 한다. 실제 검사 시각은 원래 POST 시도보다
  늦어야 하며, 원래 요청이 검사하려던 모든 대상의 같은 회차 또는 더 최신 회차를
  완전하게 검사했어야 한다. 누락된 대상, 조회 실패, 불완전 이력, 미확인 mutation,
  변조된 증거가 있으면 보류를 유지한다.
- 이벤트가 `schedule` 또는 신뢰된 `workflow_run`이라는 이유만으로 배제하지 않는다.
  이 경로는 원래 POST와 실행을 연결하는 전달 확인이 아니라, 동일 목적의 후속
  검사가 실제 이루어졌다는 확인이다. 관리자 모니터링 실행은 대체 증거가 아니다.
- 이 경우 원래 요청의 `requestOutcome=unconfirmed`와 HTTP 오류를 이력에 보존하고
  `disposition=superseded_by_verified_controller`, `intentSatisfied=true` 및 후속
  run/attempt/artifact 증거를 기록한 뒤 `pendingGate`만 종료한다. 원래 POST가
  성공·실패·미발송이었다고 바꾸지 않는다. `controllerRequestReconciled`를 전달
  성공으로 오해할 수 있는 값으로 변경하지 않는다.
- 이 판단 자체는 실행 허가도, 현재 회차 게시 성공도 아니다. 새 회차가 미완료면
  검증된 gate가 **현재 시각에** 전체 이력 두 번, 활성 작업, 15분 cooldown, rolling
  1시간 2회 상한, main/중지/회차 경계를 다시 검사한 뒤에만 새 요청을 할 수 있다.
  후속 검사 당시의 `active`는 게시 성공이 아니며 원래 상태로 보존한다.

`scripts/batch_wakeup_reconciliation.py`는 이 판단을 증거 파일로 재현하는 읽기 전용
검증기이다. 결과의 `authorizesDispatch=false`와 `publicationVerified=false`는 항상
유지한다. 원본 ZIP 검증 없이 JSON의 임의 true 값만으로 증거 검증을 대신하지 않는다.
정기 점검은 매번 원래 미확인 요청 자체를 반복 다운로드하는 데 예산을 쓰기 전에
이후의 알려진 controller 검사 증거를 함께 대조한다.

로컬 검증이 가능한 환경에서는 연결된 도구로 받은 정확한 실행 메타데이터와 완전한
해당 run의 artifact 목록에서 선택한 메타데이터, 원본 ZIP을 사용한다. 검증기는
네트워크나 운영 쓰기 없이 아래와 같이 실행한다.

```sh
python scripts/batch_wakeup_reconciliation.py \
  --gate-run gate-run.json --gate-artifact gate-artifact.json --gate-archive gate.zip \
  --controller-run controller-run.json --controller-artifact controller-artifact.json \
  --controller-archive controller.zip
```

`--controller-policy-revision`은 실제 job checkout 로그를 별도로 검증했을 때만
제공한다. run head를 확인 없이 이 옵션에 복사하지 않는다. 검증기는 입력된 정확한
ZIP을 검사하며 원격 artifact 목록의 완전성을 자체 주장하지 않는다. 결과가
`superseded_by_verified_controller`일 때만 해당 목적 충족 이력을 저장할 수 있다.

개별 배치의 실패, 조사 자체의 실패, 정상 보호 조건에 따른 보류를 구분한다.
`retry_budget`은 상한 때문에 요청하지 않은 결과이며 게시 정상이라는 뜻이 아니다.
`inspection_failed`와 `request_unknown`은 기동 작업에서도 비정상 종료로 남긴다.

## 지속 가능한 seed와 한계

기동 workflow의 main 변경 push 및 기존 일일 콘텐츠 workflow 완료는 audit-only
seed를 만든다. 최초 자동 실행에는 POST가 불가능하다. 기존 예약을 늘리지 않고
재실행 가능한 최근 job을 확보하는 경로다. GitHub 실행 자체가 장기간 생성되지
않거나 seed를 확인할 수 없으면 이를 정상으로 가장하지 않는다. GitHub의 재실행
가능 기간은 최초 실행 이후 30일이므로 만료된 run 재실행을 복구 수단으로 삼지 않는다.

## 검증과 운영 보고

구현 검증은 최소한 오래된 완료 attempt, 실제 활성 작업, 같은 건수의 attempt 변경,
두 번째 검사에서 게시 성공, 슬롯·main 변경, 중지, 상한, 변조된 ZIP, 미확인 POST,
audit-only seed의 쓰기 금지를 포함한다. 원래 복구 제어기의 모든 회귀 검사도 유지한다.
운영 보고에는 배포 SHA와 실제 run/attempt/artifact, 수집·게시·readback 시각을 남긴다.
현재 회차의 실패·미확인과 과거 관측 공백을 보존하고, 관측하지 않은 순위를 만들지 않는다.
