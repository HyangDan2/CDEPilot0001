# HCP API 계약 (protocol 1.1)

모든 응답은 JSON(`Content-Type: application/json`)이며 공통 형태를 따른다.

```json
{"ok": true, "...": "..."}
{"ok": false, "error": {"code": "E_...", "message": "사람이 읽는 설명", "details": ["선택"]}}
```

인증: `Authorization: Bearer <token>`. 토큰이 없거나 틀리면 `401 {"error":{"code":"E_UNAUTHORIZED"}}`.
요청 본문 크기는 `Content-Length`로 제한한다(`max_upload_mb`). 초과 시 `413`.

## 1. Client 표준 HCP API (`/hcp/v1`)

Relay의 공통 HCP API Connector가 호출하는 **표준** API이다. 다른 Client 구현도 이 계약만 지키면 Relay와 호환된다.

| 메서드 · 경로 | 인증 | 설명 | 성공 | 실패 |
|---|---|---|---|---|
| `GET /hcp/v1/protocol` | 없음 | 프로토콜 이름·버전·지원 버전·capabilities·`max_upload_bytes` | 200 | |
| `GET /hcp/v1/health` | 없음 | `{"status":"up"}` | 200 | |
| `POST /hcp/v1/packages` | O | 패키지 업로드 (본문 = `.hcp` 원본 바이트) | 201 `{upload_id, sha256, size, validation, package}` | 422 검증 실패(업로드 폐기), 413 |
| `GET /hcp/v1/packages/{upload_id}` | O | 업로드 정보 | 200 | 404 |
| `POST /hcp/v1/packages/{upload_id}/validate` | O | 재검증 | 200 `{validation}` | 422 |
| `POST /hcp/v1/packages/{upload_id}/compatibility` | O | 본문 `{"action":"auto\|install\|update\|import"}` | 200 `{compatibility}` | 422 `{compatibility}` |
| `POST /hcp/v1/deployments` | O | 본문 `{"upload_id", "action"}` — 설치/업데이트/Import 실행 | 201 `{deployment}` | 422 거부(상태 변경 없음), 500 설치 실패(복구됨) |
| `GET /hcp/v1/deployments?limit=N` | O | 배포 기록 목록 (최신 순) | 200 | |
| `GET /hcp/v1/deployments/{deployment_id}` | O | 배포 상태·결과 | 200 | 404 |
| `GET /hcp/v1/installed` | O | 설치 레지스트리 `{services[], modules[], materials[]}` | 200 | |

업로드 요청 헤더:
- `X-HCP-Package-Name` (선택): 원래 파일명
- `X-HCP-Package-SHA256` (선택, Relay는 항상 보냄): 기대 sha256. 다르면 `E_CHECKSUM_MISMATCH`

배포 요청 헤더: `X-HCP-Requested-By` (선택) — 기록용 요청자.

`validation` 객체: `{ok, code, errors[], package_sha256, package_bytes, manifest?}`
`compatibility` 객체: `{compatible, action, code, checks: [{check, ok, detail}]}`
`deployment` 객체:

```json
{"deployment_id": "...", "upload_id": "...", "status": "succeeded|rejected|failed",
 "requested_action": "auto", "action": "install|update|import", "requested_by": "relay:...",
 "package": {"id","type","version",...}, "hcp_version": "1.1",
 "steps": [{"step": "validate|compatibility|target|stage|activate|recover", "ok": true, "detail": "...", "at": "..."}],
 "compatibility": {...}, "result": {"action","id","type","version","previous_version","location"},
 "error": {"code","message"} | null, "recovered": false, "started_at": "...", "finished_at": "..."}
```

설치 레지스트리 항목: 서비스 `{id, version, modules{mid: ver}, attached_modules, entry, history[], installed_at, url}`,
모듈 `{id, version, ...}`, Material `{id, version, kind, url, ...}`.

## 2. Client 구현 관리 API (`/api/client`, 비표준)

Client 자체 UI용이다. Relay는 사용하지 않는다.

| 경로 | 설명 |
|---|---|
| `GET /api/client/overview` | 인스턴스 정보, 설치 현황, 배포 통계 |
| `GET /api/client/uploads?limit=N` | 업로드 목록 |
| `GET /api/client/files?path=services/<id>` | 설치 파일 목록 (`modules/<id>`, `materials/<id>`도 가능) |

정적 제공(인증 없음, 설치된 결과물 실행용): `GET /apps/<service-id>/...`, `GET /materials/<material-id>/...`

## 3. Relay 구현 API (`/api/relay`)

Relay 프론트엔드가 호출한다. Client 호출은 전부 Relay 백엔드 Connector가 대신한다.

| 메서드 · 경로 | 설명 |
|---|---|
| `GET /api/relay/health` (인증 없음) | 상태 |
| `GET /api/relay/info` | 인스턴스, 프로토콜, Target 목록, Path Relay 설정, 허용 호스트 |
| `GET /api/relay/targets` / `POST /api/relay/targets` `{name, url, token}` | Target 조회 / UI에서 추가 (호스트가 `allowed_target_hosts`에 있어야 함) |
| `POST /api/relay/targets/{name}/check` | 연결·프로토콜 호환·현재 설치 버전 조회 |
| `GET /api/relay/targets/{name}/deployments` | Target의 배포 기록 |
| `POST /api/relay/manual/upload` | Manual Relay: 본문 = 패키지 바이트, 헤더 `X-HCP-File-Name`(URL 인코딩 허용), 선택 `X-HCP-Package-SHA256` |
| `GET /api/relay/path/config` | 설정된 Source 경로와 허용 루트 |
| `POST /api/relay/path/check` `{path}` | 경로 접근 확인 (`E_PATH_NOT_ALLOWED`, `E_PATH_NOT_FOUND`, `E_PATH_ACCESS_DENIED`, `E_PATH_UNAVAILABLE`) |
| `POST /api/relay/path/list` `{path}` | `.hcp` 목록과 각 Manifest 요약 (조회 시점 기준, 자동 갱신 없음) |
| `POST /api/relay/path/stage` `{path, file}` | 경로의 패키지를 Relay로 반입(사이드카 있으면 대조) |
| `GET /api/relay/staged[/{id}]` | 반입 패키지와 Relay 검증 결과 |
| `POST /api/relay/jobs` `{staged_id, target, action, mode: check\|deliver, wait?}` | Supervisor 요청 작업 시작 (202, `wait:true`면 완료 후 200) |
| `GET /api/relay/jobs[/{id}]` | 작업 상태·단계 로그·결과 |

작업 단계: `relay-verify → connect → protocol → installed → upload → validate → compatibility → (deliver) deploy → verify-installed`.
작업 상태: `queued`, `running`, `checked`(호환), `incompatible`(check 모드 거부), `succeeded`, `failed`.
Connector 오류: `E_TARGET_UNREACHABLE`, `E_TARGET_UNAUTHORIZED`, `E_TARGET_ERROR`.

## 4. Provider 정적 다운로드 프로토콜

HTTP `GET`만 사용한다. 경로는 [`HCP-SPEC.md` §8](HCP-SPEC.md#8-provider-정적-레지스트리-다운로드-프로토콜) 참고.
다운로드한 사람은 `artifacts/<파일>.hcp`와 `.hcp.sha256`을 함께 받아 Relay로 전달한다.
