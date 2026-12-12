# HCP Client

## 설정 키

| 키 | 설명 |
|---|---|
| `host`, `port`, `data_dir` | 필수 |
| `install_root` | 설치 루트 (기본 `data_dir/installed`) |
| `auth_token_file` / `auth_token_env` / `auth_token` | 표준 HCP API·UI 토큰 |
| `max_upload_mb` | 업로드 한도 (기본 512) |
| `keep_backups` | 남길 설치 직전 백업 수 (기본 3) |
| `access_log` | 접근 로그 경로 (기본 `data_dir/access.log`) |

## 동작

- 표준 HCP API(`/hcp/v1/...`)로만 패키지를 받는다. 받은 즉시 독립 검증하고, 실패하면 파일을 지운다.
- 호환성 판정 후 Staging → 원자적 교체 → 레지스트리 기록. 도중 실패 시 이전 상태로 복구한다.
- 설치 위치: `services/<id>`, `modules/<id>`, `materials/<id>` (설치 루트 밖으로 나가는 경로는 거부).
- 서비스 제공: `/apps/<id>/`, Material: `/materials/<id>/` (인증 없음, 정적 파일).
- Client UI: 설치된 프로젝트·서비스, 모듈 버전(내부/독립), 버전 이력, 배포 기록(단계·호환성 결과·오류), 업로드 기록.
- 일반 셸·원격 실행 기능은 없다.
