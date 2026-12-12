# HCP 설치·운영 가이드

HCP(HyperDimensional Connection Protocol) 레퍼런스 구현의 설치와 운영 방법이다.
프로토콜 계약은 [`spec/HCP-SPEC.md`](../spec/HCP-SPEC.md), HTTP 계약은 [`spec/API.md`](../spec/API.md)를 본다.

## 1. 구성과 배치

| 구성요소 | 위치 | 번들 | 실행 |
|---|---|---|---|
| HCP Provider | HD HQ (빌드 PC) + 정적 호스팅 | `hcp-provider-<ver>.zip` | 정적 파일 (서버 없음) |
| HCP Relay | Enterprise Cloud PC | `hcp-relay-<ver>.zip` | `python -m relay run --config relay.json` |
| HCP Client | AF Server | `hcp-client-<ver>.zip` | `python -m client run --config client.json` |

- 필요 환경: Python 3.11 이상 (3.11 / 3.12 / 3.13에서 시험함). 외부 패키지·인터넷·CDN 불필요.
- 브라우저: 각 UI는 로컬 자산만 사용한다(외부 요청 없음).
- 번들 만들기: 저장소 루트에서 `python tools/build_dist.py` → `dist/` (같은 커밋이면 같은 바이트, `--check`로 확인).

## 2. 공통 원칙

- 모든 주소·포트·경로·토큰은 설정 파일에 둔다. 코드에는 기본 포트나 주소가 없다.
- 설정 파일 안의 상대 경로는 **설정 파일이 있는 폴더 기준**이다.
- 토큰은 `auth_token_file`(권장, 권한 600), `auth_token_env`(환경변수 이름), `auth_token`(값 직접) 중 하나로 준다.
  `init-config`가 무작위 토큰 파일을 만든다.
- 자동 반입·자동 동기화는 없다. 모든 전달은 Supervisor가 Relay UI에서 누른 작업 단위로만 일어난다.
- 패키지 내용은 실행되지 않는다. Client는 파일을 배치하고 정적으로 제공할 뿐이다.

## 3. Client 설치 (AF Server)

```
unzip hcp-client-<ver>.zip && cd hcp-client-<ver>
python -m client init-config --out client.json --host <Relay가 접근할 AF 주소> --port <포트> --data-dir data
python -m client run --config client.json
```

- `client.token`을 안전한 방법으로 Relay 운영자에게 전달한다(Relay 설정의 `token_file`).
- 데이터 폴더: `data/registry.json`(설치 레지스트리), `data/uploads/`, `data/deployments/`, `data/installed/`(설치 루트), `data/.backup/`(최근 `keep_backups`개).
- 설치된 서비스: `http://<AF>:<포트>/apps/<서비스ID>/`, Material: `/materials/<ID>/`. Provider·Relay가 꺼져 있어도 동작한다.
- Client UI: `http://<AF>:<포트>/` (토큰 입력) — 설치 현황, 모듈 버전, 이력, 배포 결과, 업로드 기록.

자세한 설정: [CLIENT.md](CLIENT.md)

## 4. Relay 설치 (Enterprise Cloud PC)

```
unzip hcp-relay-<ver>.zip && cd hcp-relay-<ver>
python -m relay init-config --out relay.json --host 127.0.0.1 --port <포트> --data-dir data
```

`relay.json`에 Target과 Path Relay를 채운다 (예시: `config/relay.example.json`).

```json
"allowed_target_hosts": ["<AF 주소>"],
"targets": [{"name": "af-server", "url": "http://<AF 주소>:<Client 포트>", "token_file": "af-server.token"}],
"path_relay": {"sources": ["\\\\tsclient\\D\\HCP\\Releases"], "allowed_roots": ["\\\\tsclient\\D\\HCP"]}
```

```
python -m relay run --config relay.json
```

- Relay UI: `http://127.0.0.1:<포트>/` (Relay 토큰 입력). Cloud PC 안에서만 열리도록 `host`를 `127.0.0.1`로 두는 것을 권장한다.
- Path Relay는 `allowed_roots` 안의 경로만 읽는다. RDP 드라이브 리디렉션이 꺼져 있으면 `E_PATH_UNAVAILABLE` 등으로 보고하며, 우회하지 않는다.

자세한 사용법: [RELAY.md](RELAY.md)

## 5. Provider 운영 (HD HQ)

패키지를 만들고 정적 사이트를 생성해 정적 호스팅에 올린다. 자세한 내용: [PACKAGING.md](PACKAGING.md), [PROVIDER.md](PROVIDER.md)

## 6. 일상 운영 흐름

1. HQ: 패키지 생성 → `provider-build` → 정적 호스팅에 게시
2. Local PC: Provider 화면에서 `.hcp`와 `.sha256`을 함께 내려받음
3. Cloud PC로 전달: Relay UI에 끌어다 놓기(Manual) 또는 RDP 드라이브 폴더에 두고 Path Relay로 반입
4. Relay UI: Target 연결 확인 → 현재/대상 버전 확인 → 호환성 확인 → 설치/업데이트/Import 요청 → 단계 로그 확인
5. Client UI 또는 `/apps/<id>/`에서 결과 확인

## 7. 장애 대응

| 증상 | 원인과 조치 |
|---|---|
| `E_TARGET_UNREACHABLE` | Client 미기동, 방화벽, 주소 오류. AF에서 `/hcp/v1/health` 확인 |
| `E_TARGET_UNAUTHORIZED` | Relay의 `token_file`이 Client 토큰과 다름 |
| `E_CHECKSUM_MISMATCH` | 전달 중 손상 또는 `.sha256` 불일치. Provider에서 다시 내려받음 |
| `E_PATCH_BASE_INVALID` | 설치 버전과 패치 기준 버전이 다름. 순서대로 패치하거나 Initial로 교체 |
| `E_PATH_NOT_ALLOWED` / `E_PATH_UNAVAILABLE` | 경로가 허용 루트 밖이거나 RDP 리디렉션이 없음. 설정·RDP 정책은 운영 담당자가 결정 |
| 설치 중 오류 (`E_INSTALL_FAILED`, `recovered: true`) | 이전 상태로 자동 복구됨. 서버 로그와 배포 기록 확인 |

로그: 각 서버 `data/access.log`(JSON 한 줄씩), Relay `data/jobs/*.json`, Client `data/deployments/*.json`.

## 8. 백업과 복구

- Client: `data/` 폴더 전체를 백업하면 레지스트리·설치본·기록이 모두 포함된다.
- 각 설치 직전 트리는 `data/.backup/<배포ID>`에 최근 `keep_backups`개가 남는다. 수동 복구가 필요하면 서버를 멈추고
  `data/installed/services/<id>`를 해당 백업으로 바꾼 뒤 `registry.json`의 버전을 맞춘다. (자동 롤백 기능은 설치 실패 시에만 동작)
