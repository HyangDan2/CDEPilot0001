# HCP Relay 사용법

Relay UI(`http://127.0.0.1:<포트>/`)에서 Supervisor가 모든 작업을 직접 요청한다.

1. **Target Client**: 대상 선택 → `연결 확인`. 연결 상태, Client 프로토콜 버전, 현재 설치된 서비스·모듈·Material 버전이 표시된다.
   설정 파일 외에 UI에서 Target을 추가할 수 있으나, 호스트가 `allowed_target_hosts`에 있어야 한다.
2. **패키지 반입**
   - Manual Relay: `.hcp`를 끌어다 놓거나 `파일 선택`. `.sha256` 사이드카 값은 Path Relay에서 자동 대조되며, Manual은 API 헤더로 줄 수 있다.
   - Path Relay: Source Directory(예: `\\tsclient\D\HCP\Releases`) → `접근 확인` → `목록 조회 / 갱신` → 원하는 패키지 `반입`.
     목록은 누를 때만 갱신된다(자동 감시 없음).
3. **선택한 패키지**: 패키지 정보, 현재 설치 버전 vs 대상 버전, 반입 경로, SHA-256, Relay 검증 결과.
4. `호환성 확인`: Client에 업로드·검증·호환성 판정만 하고 설치하지 않는다.
   `설치 / 업데이트 요청`(patch는 `업데이트 요청`, module·material은 `Import 요청`): 실제 배포.
5. **진행 상태 및 로그**: 단계별(Relay 검증 → 연결 → 프로토콜 → 설치 상태 → 업로드 → 검증 → 호환성 → 배포 → 설치 확인) 성공·실패와 오류 코드.

Relay 검증에 실패한 패키지(손상, 체크섬·사이드카 불일치, 지원하지 않는 프로토콜)는 Client로 보내지 않는다.

## 설정 키

| 키 | 설명 |
|---|---|
| `host`, `port`, `data_dir` | 필수 |
| `auth_token_file` / `auth_token_env` / `auth_token` | Relay UI·API 토큰 |
| `targets[]` | `{name, url, token_file | token_env | token}` |
| `allowed_target_hosts` | UI에서 추가할 수 있는 Target 호스트 |
| `path_relay.sources` | UI에 미리 보일 Source Directory |
| `path_relay.allowed_roots` | 읽기를 허용할 루트(이 밖은 거부) |
| `client_timeout_s`, `max_upload_mb` | 타임아웃, 업로드 한도 |
