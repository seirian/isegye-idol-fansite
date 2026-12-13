# 멜론 차트 실측 누락 감소 — 경량 캡처와 검증된 복구

2026-11-18 사용자 요청: 이세계차트처럼 시간별 차트가 촘촘히 쌓이도록 기존 누락 구조를 보완한다.

## 범위 및 원칙

- **원본**: 멜론 공개 TOP100, HOT100(100일) 100곡 전체 순위와 원본 발표 시각만 검증한다. 우회·비공개 자료·가사·로그인·음원 다운로드 없음.
- **경량 수집**: `melon-chart-capture.yml`은 매시 KST 00시와 07~23시에 :11/:37 두 번 독립 실행한다. `isegye-melon-capture` 전용 동시 실행 그룹으로 기존 운영 SFTP/배포 대기열에 들어가지 않는다.
- **시간 증거**: `scripts/album_chart_capture.py`는 해당 시간의 완전한 1~100위와 곡 ID 100개, 멜론 발표 시각, 응답 SHA-256을 확인한다. 하나라도 실패하면 해당 차트를 기록하지 않는다. 부분 성공은 실패 상태와 함께 보존한다. 전체 표는 접근 제한된 GitHub Actions 아티팩트에만 30일 보관하며 사이트로 노출하지 않는다.
- **누락 병합**: 기존 `albums-daily.yml`의 `album_observation_archive.py`가 운영 누적 스냅샷을 복원한 후, 등록 곡의 시간별 누락에 해당하는 캡처 아티팩트만 조회한다. `album_capture_recovery.py`가 동일 저장소/main 워크플로, 해당 실행·attempt, SHA-256 ZIP, 멜론 출처 및 발표 시각, 전곡 순위의 유일성을 검증한다. **전체 100곡을 검증한 경우에만 차트 미진입(out)을 증명**한다.
- **발행**: 기존 앨범 작업이 누락 복구 점수를 병합한 후 검증 및 최신 멜론 수집을 수행한다. 원래 발표 시각을 유지하며 1시간치 순위를 추정하거나 현재 시각으로 덮어쓰지 않는다. 기존 이미 유효한 관측값은 우선하며 충돌은 보고한다. 게시·재조회, 기존 앨범·배포 잠금/중지/접근권한 정책은 유지한다.
- **새벽 중지**: KST 01:00~06:59는 경량 캡처도 수집하지 않는다. HOT100은 새벽 새 차트 발표가 없으며, TOP100도 기존 사용자 지정 운영시간 외에는 수집하지 않는다.
- **과거 기록**: 이 개선 이전 이미 지나간 시간의 순위는 이 새 작업만으로 생기지 않는다. 2026-11-18 KST 09/10/18시 누락은 별도 검증된 과거 원본/가이섬 등 출처의 자료가 확인될 때에만 별도 보충한다. 가이섬 연속 자동 크롤링을 새로 시작하지 않는다.
- **별도 스케줄러**: 이 캡처 역시 GitHub Actions를 사용하므로 GitHub 전체 예약 장애를 단독 해결하지는 못한다. 기존 독립 ChatGPT 시간별 복구 점검(설정됨)을 유지하며, 추가 서버 cron 등은 실제 인프라/권한과 비용 확인 후 구성한다. 새 환경 변수·토큰·유료 서비스를 만들지 않는다.

## 검증과 상태

- `python -m unittest tests/test_album_chart_capture.py -v` 또는 `python -m unittest discover -s tests -p 'test_*.py' -v`로 수집 시각, 원본 100순위, SHA·실행 시도 바인딩, 위조된 출처, 동일 시간 중복·충돌·차트 밖, 야간 중지, 운영 비밀값 분리를 검사한다.
- 아티팩트 이름은 `melon-chart-capture-{runId}-{attempt}`다. 같은 run 재실행도 새 attempt의 증거를 따로 남기며 overwrite로 이전 증거를 지우지 않는다. watchdog·모니터는 정확한 현재 attempt 이름을 우선하고, 그 이름 자체가 없을 때만 legacy `melon-chart-capture`를 JSON의 동일 run/attempt 검증 아래 읽는다. 새 이름의 증거가 손상·중복·만료됐으면 legacy로 바꾸어 정상 처리하지 않는다.
- 원본 `melon-chart-capture.json`의 `status`, `charts[*].sourceAt`, `errors`와 `daily-albums-*`의 `albums-recovery.json` (`sourceType: melon_public_full_chart`, `addedPoints`, `captureMissingAfter`)를 확인한다. 앨범 병합은 새 이름과 legacy를 모두 읽고 원본 attempt API로 검증하므로, 이전 attempt의 실제 원문 시각도 보존할 수 있다. 같은 attempt의 새 이름이 존재하면 legacy 사본으로 실패를 숨기지 않는다.
- 복구 소비자는 새 이름을 찾기 위해 저장소 artifact 목록을 최대 12페이지 조회한다. 기존 전체 복구 deadline 120초와 후보 80개 상한을 유지한다. `captureInspection`에 요청한 원시각 범위(`targetSourceWindow*`)·호출 수·페이지/후보 예산·확인 건수·목록 완전성을 남기며, 상한에서 끝난 목록은 `CaptureListingIncomplete`와 남은 `captureMissingAfter`로 보고한다. `listingScope=repository_artifacts`의 `listingComplete`는 목록 열거의 완전성으로, 48시간 전체 증거 확보나 모든 차트 공백 해소를 뜻하지 않는다.
- 저장소 목록이 불완전하면 후보 run의 artifact 목록을 추가로 완전히 확인한 뒤 검증된 일부만 병합한다. 이 목록은 run당 최대 100개 한 페이지로 제한하고, 확인된 결과는 그 검사 안에서만 재사용한다. 목록 미확인·이름 중복·명시된 새 이름 존재 시 legacy 채택을 거부하며 고정 `reason`을 보존한다. 추가 요청도 `apiCalls`와 `runArtifactQueries`에 포함한다.
- 녹색 워크플로·캡처 아티팩트만으로 운영 반영 완료가 아니다. `albums-publication.json`의 `status=published`, `verifiedReadback=true`, 현재 시각 원본, 실제 사이트 그래프의 원본 시간 기록 및 앞선 누락 해소 여부를 함께 대조한다.
- 기준 지표는 정상 발표 대상 슬롯 중 **양쪽 차트+등록 곡 전체가 검증된 비율**이다. 목표 99.5%를 설정할 수 있지만 실제 측정 전 달성했다고 주장하지 않는다.
- 보존 기간은 차트 관측 최근 30일, 캡처 아티팩트 30일이며, 확인되지 않은 순위는 계속 공백으로 표시한다.

관련 구현: `.github/workflows/melon-chart-capture.yml`, `scripts/album_chart_capture.py`, `scripts/album_capture_recovery.py`, `scripts/album_observation_archive.py`, `tests/test_album_chart_capture.py`.

## 2026-12-14 R-05 정비 후보: 독립 원본 우선 복구

- #201 이후 독립 멜론 관측의 기존 cron만 유지하며 앨범 게시 및 기존 복구기/시험은 수동 전용 또는 중지 상태를 유지한다. 이 변경은 예약 재활성화, 인아워넷 쓰기, 원본 생성 또는 별도 수집 서비스 도입이 아니다.
- 복원된 운영 스냅샷의 기존 유효 관측점은 계속 우선한다. 48시간 누락을 조사할 때 독립적인 전체 차트 증거를 먼저 확인하고, 같은 120초의 요청 시작 예산에서 남은 시간으로 기존 앨범 스냅샷(첫 목록 페이지, 최대 40개)을 보조 검사한다. 이전 구현은 앨범 목록/후보가 먼저 예산을 사용하거나 목록 오류로 독립 원본 검사 자체를 건너뛸 수 있었다. 실제 모든 장애가 그 원인이라는 뜻은 아니다.
- 네트워크 요청 시작 전 현재 허용 시간 및 공유 deadline 확인, HTTP timeout 상한을 남은 예산으로 제한한다(소켓 읽기 완료의 절대 시간 보장은 아님). 새 읽기 요청을 위한 예산이 소진되거나 야간 경계에 도달하면 남은 후보를 미검사로 남긴다. 독립 원본과 보조 목록의 오류를 분리하고 이전 단계의 검증된 관측을 보존한다. 기존 스냅샷의 run ID 및 artifact 이름의 attempt를 정확한 완료 attempt API와 대조하고 ZIP 크기·해시·기존 출처 검사를 유지한다.
- 새 보고 필드: recoveryInspection, albumArchiveInspection, captureMissingAfterIndependent. captureMissingAfter는 두 경로 이후에도 남은 48시간 공백을 나타낸다. 목록 제한, 실패, 남은 공백이 없는 것, 실제 원본 미수집, 운영 게시 미완료는 서로 다르다. 독립 관측 목록의 기존 페이지/후보 한도 및 소스 검증은 유지한다.
- 회귀 테스트: test_album_hourly_recovery_priority.py. 기존 공개 차트와 스냅샷 검증 외에 원본 우선순위, 보조 목록 실패 후 증거 보존, 전체 예산 소진, 야간 경계, 정확한 attempt 검증 및 유효 관측 불변을 검사한다. 실제 운영 정상화는 별도의 허용 시간 단일 게시, 원본/회차, verifiedReadback 및 잠금 반환 증거로 확인한다.

### 공개 출처 PR 검증의 야간 정책

- PR #202의 첫 공개 출처 검사 49134530807/1에서 12/14 01:31 KST의 `daily_albums.py`는 정상적으로 paused를 반환했지만 다음 `--check`가 오래된 스냅샷을 최신 자료로 검증해 실패했다. 이 오류는 기존 운영 잠금 사고나 실제 새 멜론 응답 오류로 분류하지 않는다.
- `album_source_validation.py`는 기존 PR 전용 검증 단계마다 실제 허용 시간을 확인하고, 기존 subprocess 시간 한도 및 야간 경계를 사용한다. 계획된 중지에서는 `deferred_night_pause` / `liveValidated=false`를 산출물과 요약에 기록하고, 이미 시작한 명령의 오류는 실패로 보존한다. 모든 실제 공개 출처 수집 및 기존 엄격한 `--check`를 성공해야만 `live_verified`다. 야간 보류를 성공한 원본 관측/검증 또는 병합 승인으로 사용하지 않는다. 다음 허용 시간에 현재 후보의 실제 출처 검증을 1회 별도 확인한다. 기존 PR 트리거 외 신규 cron/dispatch/운영 쓰기 없음.
