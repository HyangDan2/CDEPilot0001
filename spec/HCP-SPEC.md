# HCP 명세 (HCP Specification) v1.1

| 항목 | 값 |
|---|---|
| 프로토콜 약칭 | **HCP** |
| 내부 명칭 | HyangDan2 Colony Protocol |
| 대외 명칭 | HyperDimensional Connection Protocol |
| 현재 프로토콜 버전 | `1.1` (지원: `1.0`, `1.1`) |
| 구현체 | HCP Provider · HCP Relay · HCP Client |
| 저장소 식별자 | CDEP (CDEPilot0001) — 프로젝트/저장소 식별에만 사용 |

이 문서는 규범(normative) 명세이다. "해야 한다(MUST)", "하지 않는다(MUST NOT)"는 필수 요구이다.
JSON 구조의 기계 판독 표현은 [`manifest.schema.json`](manifest.schema.json), HTTP 계약은 [`API.md`](API.md)에 있다.
레퍼런스 구현은 `hcp/`(Core), `provider/`, `relay/`, `client/`이다.

## 1. 토폴로지와 역할

```
HD HQ ── HCP Provider (정적 HTTP 호스팅)
            │  HTTP 다운로드 (사람이 내려받음)
            ▼
   Enterprise Local PC
            │  수동 전달 또는 승인된 경로 (예: RDP 리디렉션 드라이브 \\tsclient\D)
            ▼
   Enterprise Cloud PC ── HCP Relay (FE + BE)
            │  HCP API (HTTP, Bearer 토큰)
            ▼
   AF Server ── HCP Client (FE + BE + 설치 엔진)
```

- **Provider**는 정적 파일만 제공한다. 실행 코드·서버 API가 없으며 GitHub Pages 같은 정적 호스팅에서 동작한다.
- **Relay**는 Supervisor의 명시적 요청이 있을 때만 패키지를 반입(Manual 또는 Path)하고 Client로 전달한다. 자동 반입·자동 동기화는 없다.
- **Client**는 패키지를 검증·호환성 판정·설치하며, 설치된 서비스를 Provider·Relay 없이 독립적으로 제공한다.
- Provider와 Client는 직접 통신하지 않는다(MUST NOT). Client는 Provider 주소를 알지 못한다.
- 모든 Client 호출은 Relay 백엔드의 공통 HCP API Connector를 통한다. Relay 프론트엔드는 Client를 직접 호출하지 않는다.

## 2. 버전 체계

| 축 | 형식 | 예 |
|---|---|---|
| 프로토콜 (`hcp_version`) | `MAJOR.MINOR` | `1.1` |
| 패키지 버전 (`package.version`) | `MAJOR.MINOR.PATCH` (숫자만, 앞자리 0 금지) | `1.2.0` |
| 모듈 버전 (`modules[].version`) | `MAJOR.MINOR.PATCH` | `1.0.3` |

**범위(range)** 는 공백으로 구분한 비교식의 AND이다. 비교 연산자: `>=`, `>`, `<=`, `<`, `=`(또는 연산자 없음). `*`는 모든 버전.
예: `>=1.0.0 <2.0.0`, `=1.1.0`, `*`.

## 3. 패키지 형식

- 파일 확장자 `.hcp`, 명명 규칙 `<id>-<version>-<type>.hcp`.
- ZIP 컨테이너. 항목은 정확히 `hcp-manifest.json` 1개와 `payload/<상대경로>` 파일들뿐이어야 한다.
  디렉터리 항목, 심볼릭 링크, 선언되지 않은 항목, 누락된 항목이 있으면 거부한다.
- 패키저는 결정적(deterministic)으로 만든다: 정렬된 항목, 고정 타임스탬프(1980-01-01), 고정 권한. 같은 입력은 같은 바이트를 낸다.
- 패키지 옆에 `<파일>.sha256` 사이드카(`<sha256>  <파일명>`)를 둔다. 수신 측은 사이드카가 있으면 대조한다.
- 크기 한도: 패키지 2 GiB, 압축 해제 합계 4 GiB, Manifest 8 MiB, 파일 100,000개.

### 3.1 패키지 유형

| 유형 | 용도 | 설치 위치 (Client) | 동작 |
|---|---|---|---|
| `initial` | 서비스 전체 배포 | `services/<id>` | 최초 설치, 또는 상위 버전으로 **전체 교체** 업데이트 |
| `patch` | 서비스 파일 단위 업데이트 | `services/<id>` | `patch_base`와 일치하는 설치본에 파일 추가·교체·삭제 |
| `module` | 모듈 추가·갱신 | `install.service`가 있으면 `services/<svc>/<install.path>`, 없으면 `modules/<id>` | Import |
| `material` | 콘텐츠·데이터(예: 레슨) | `materials/<id>` | Import |

Patch는 파일 단위이다. 바이너리 델타 엔진은 없다.

## 4. Manifest (`hcp-manifest.json`)

| 키 | 필수 | 설명 |
|---|---|---|
| `hcp_version` | O | 프로토콜 버전 |
| `package.id` / `type` / `version` | O | `[a-z0-9][a-z0-9._-]{0,63}` / 유형 / 버전 |
| `package.name` / `description` / `kind` | | 표시용 (material의 `kind` 예: `lesson`) |
| `modules[]` `{id, version}` | | initial·patch가 포함하는 내부 모듈과 버전 |
| `compatibility.supported_range` | | 교체(업데이트) 가능한 **설치 버전** 범위 (initial·module·material) |
| `compatibility.patch_base` | patch만 필수 | 패치가 적용될 정확한 기준 버전 |
| `compatibility.requires[]` | | `{kind: service\|module\|material, id, service?(module만), range}` — 현재 설치 상태로만 판정 |
| `payload.files[]` `{path, size, sha256}` | O | 페이로드 파일 목록과 체크섬 |
| `payload.delete[]` | | patch만: 삭제할 파일 |
| `payload.digest` | O | `"sha256:" + sha256(canonical JSON {files:[[path,size,sha256]...] 정렬, delete: 정렬})` |
| `origin.provider` | O | 출처 Provider 이름. `source`, `created_at`, `tool` 선택 |
| `install.entry` | | 서비스 진입 파일 (initial·patch) |
| `install.service` / `install.path` | | module을 서비스 안에 설치할 때 |
| `install.preserve[]` | | **1.1 전용**. 전체 교체·패치 시 유지할 경로 (예: `data/`) |

검증은 엄격하다. 알 수 없는 키, 잘못된 타입, 누락은 오류이다(fail-closed).
모든 경로는 `safe_relpath` 규칙을 따른다: 상대 POSIX 경로, `/`·`\`·`:` 시작/포함 금지, `.`/`..`/빈 세그먼트 금지, 제어문자 금지.

### 4.1 프로토콜 1.0과 1.1

1.1은 1.0의 상위집합이다. 1.1 Client는 1.0 패키지를 그대로 받는다(하위 호환).
1.0 Manifest에 `install.preserve`가 있으면 무효이다. 1.0만 아는 수신자는 1.1 패키지를 거부한다(상위 비호환).

## 5. 무결성 검증 (수신 시 매번)

1. ZIP 구조 (손상 → `E_PACKAGE_CORRUPT`)
2. 사이드카 또는 `X-HCP-Package-SHA256` 대조 (불일치 → `E_CHECKSUM_MISMATCH`)
3. 프로토콜 버전 지원 여부 (→ `E_PROTOCOL_UNSUPPORTED`)
4. Manifest 스키마·`payload.digest` (→ `E_MANIFEST_INVALID`)
5. 경로 안전성 (→ `E_UNSAFE_PATH`)
6. 항목 집합 일치와 파일별 크기·sha256 (→ `E_CHECKSUM_MISMATCH` / `E_PACKAGE_CORRUPT`)

Relay는 반입 시 이 검증을 하고, Client는 업로드 수신 시 다시 독립적으로 검증한다. 설치 직전 추출할 때도 경로와 해시를 재확인한다.

## 6. 호환성 계약

정책: **하위 호환(Backward Compatible), 상위 비호환(Forward Incompatible), Fail-Closed.**
의존성 해석기(resolver)는 없다. 요구사항은 지금 설치된 것으로 충족되거나, 아니면 거부된다.

| 검사 | 규칙 | 실패 코드 |
|---|---|---|
| 프로토콜 | `hcp_version`이 Client 지원 목록에 있어야 함 | `E_PROTOCOL_UNSUPPORTED` |
| Initial 최초 설치 | 같은 id 미설치 | — |
| Initial 교체 | 패키지 버전 > 설치 버전, 설치 버전이 `supported_range` 안 | `E_PACKAGE_VERSION_INCOMPATIBLE` |
| Patch | 설치 버전 == `patch_base`, 패키지 버전 > `patch_base` | `E_PATCH_BASE_INVALID` / `E_PACKAGE_VERSION_INCOMPATIBLE` |
| Module/Material | 이미 있으면 더 높은 버전이어야 하고 `supported_range` 충족 | `E_PACKAGE_VERSION_INCOMPATIBLE` |
| 서비스 내 모듈 | 서비스 안 모듈이 다운그레이드되면 거부 | `E_MODULE_VERSION_INCOMPATIBLE` |
| `requires` | 지금 설치된 버전이 범위를 만족 | service: `E_PACKAGE_VERSION_INCOMPATIBLE`, module: `E_MODULE_VERSION_INCOMPATIBLE`, material: `E_REQUIREMENT_UNMET` |
| 의존 대상 보호 | 변경 후에도 이미 설치된 항목들의 `requires`가 계속 충족되어야 함 | 동일 |
| 요청 동작 | 요청 `action`(install/update/import)이 판정 결과와 다르면 거부 | `E_ACTION_MISMATCH` |

**거부된 패키지는 어떤 상태도 바꾸지 않는다.** 판정은 설치 전에 끝나며, 설치 중 오류가 나면 이전 상태로 복구한다(§7).

## 7. 설치 엔진 (Client)

1. 업로드 수신 → 독립 검증(§5) → 실패 시 업로드 파일 삭제, 상태 변경 없음
2. 호환성 판정(§6) → 실패 시 상태 변경 없음 (배포 기록 `status: rejected`)
3. 대상 경로 확인: 설치 루트 밖이거나 서비스 밖으로 나가는 경로 → `E_UNAUTHORIZED_PATH`
4. Staging: `.staging/`에 새 트리 구성. patch·서비스 내 module은 현재 트리를 복사한 뒤 적용, initial 교체는 `preserve` 경로와 부착 모듈을 이어받음.
   추출 시 경로와 sha256을 다시 확인하고, `install.entry` 파일이 없으면 `E_INSTALL_VERIFY` (아직 상태 변경 없음)
5. 활성화: 현재 트리를 `.backup/`으로 옮기고 새 트리를 `os.replace`로 교체 (원자적 이름 변경)
6. 레지스트리 갱신 (임시 파일 + 원자적 교체)
7. 5~6 중 실패하면 백업을 되돌리고 레지스트리를 복원, 배포 기록에 `recovered: true` (→ `E_INSTALL_FAILED`)

패키지 내용은 실행하지 않는다(MUST NOT). 설치 스크립트·훅이 없다. 일반 셸·원격 실행 엔진이 없다.
설치된 서비스는 Client가 정적 파일로 `/apps/<id>/`, Material은 `/materials/<id>/`에서 제공한다.

## 8. Provider 정적 레지스트리 (다운로드 프로토콜)

Provider는 아래 정적 파일을 게시한다. 모든 경로는 상대 경로이며 하위 경로(예: `/CDEPilot0001/`)에 배치해도 동작한다.

| 경로 | 내용 |
|---|---|
| `hcp/v1/protocol.json` | 프로토콜 이름·버전·지원 버전·Provider 이름 |
| `hcp/v1/registry.json` | 프로젝트 → 릴리스(버전) → 패키지. 패키지마다 artifact 경로, sha256, size, Manifest 요약, 상세 JSON 경로 |
| `hcp/v1/catalogue.json` | 모든 패키지의 평면 목록 (artifact, sha256, size, Manifest 요약) |
| `hcp/v1/modules.json` / `materials.json` | 모듈·Material 카탈로그 (initial에 포함된 내장 모듈 포함) |
| `hcp/v1/packages/<id>/versions.json` | 패키지별 버전 목록 |
| `hcp/v1/packages/<id>/<ver>/<type>.json` | 해당 패키지의 전체 Manifest (패키지 안의 `hcp-manifest.json`과 동일) |
| `artifacts/<파일>.hcp`, `.hcp.sha256` | 실제 다운로드 파일 |

## 9. 보안 요구사항

- CDN·외부 리소스 없음. 모든 자산은 로컬에 번들된다. 폐쇄망에서 동작한다.
- 설정은 외부 JSON 파일로 분리한다. 코드에 IP·절대경로·포트·자격증명을 하드코딩하지 않는다.
- 최소 인증: Relay·Client API는 Bearer 토큰(설정 파일, 환경변수 또는 토큰 파일). Client 표준 HCP API 중 `protocol`, `health`만 인증 없이 열린다.
- 경로 탐색(path traversal) 방지: 패키지 경로, Relay 경로, Client 설치 경로 모두 검사한다.
- 패키저는 비밀정보 파일명(`.env`, `*.pem`, `*.key`, `id_rsa*`, `.npmrc`, `credentials*.json` 등)과 비밀 패턴(개인키, AWS/GitHub/Slack/OpenAI/Google 키 형식)이 있으면 패키지 생성을 거부한다.
- Relay Path Adapter는 `path_relay.allowed_roots` 안의 디렉터리만 읽는다. 권한 변경·RDP 정책 우회를 하지 않는다.
- Relay는 Target URL을 설정 파일 또는 `allowed_target_hosts`에 있는 호스트로만 허용한다.

## 10. 오류 코드

| 코드 | 의미 |
|---|---|
| `E_PACKAGE_CORRUPT` | ZIP 손상, 구조 위반 |
| `E_CHECKSUM_MISMATCH` | 패키지 또는 파일 체크섬 불일치 |
| `E_MANIFEST_INVALID` | Manifest 스키마 위반, digest 불일치 |
| `E_PROTOCOL_UNSUPPORTED` | 지원하지 않는 프로토콜 버전 |
| `E_UNSAFE_PATH` | 패키지 안 경로가 안전하지 않음 |
| `E_PACKAGE_VERSION_INCOMPATIBLE` | 패키지(서비스) 버전 비호환 |
| `E_MODULE_VERSION_INCOMPATIBLE` | 모듈 버전 비호환 |
| `E_PATCH_BASE_INVALID` | 패치 기준 버전 불일치 |
| `E_REQUIREMENT_UNMET` | 요구 Material 등 미충족 |
| `E_ACTION_MISMATCH` | 요청 동작과 판정 동작 불일치 |
| `E_UNAUTHORIZED_PATH` | 허용되지 않은 설치·반입 경로 |
| `E_INSTALL_VERIFY` | Staging 결과 검증 실패 (진입 파일 누락 등, 상태 변경 없음) |
| `E_INSTALL_FAILED` | 설치 중 오류 (복구됨) |

## 11. 범위 밖

Node N, 재귀 연합, Client→Provider 승격, 자동 재공급, Control Tower, 상호연결 플랫폼, 서비스 디스커버리, 자동 동기화,
고급 PKI, 의존성 해석기, 일반 원격 실행, Web-HQ/Server-HQ 통합, AF 직접 배포, R1.0 릴리스.
