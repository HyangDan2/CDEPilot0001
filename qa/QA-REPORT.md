# HCP 레퍼런스 구현 QA 보고서

- 시험한 코드: `beta` 커밋 `e4c55c64508a0bd8807a772db53d207260cd0e05`
- 시험 일시: 2026-12-12 (UTC 14:19 전후)
- 환경: Linux 컨테이너, Python 3.11 / 3.12 / 3.13, Node.js 22 (jsdom 26은 시험 도구로만 사용, 저장소 의존성 아님)
- 증적: [`qa/evidence/`](evidence/) (이 보고서와 같은 커밋에 포함)

## 1. 시험 종류

| 시험 | 실행 방법 | 결과 | 증적 |
|---|---|---|---|
| 단위 시험 51개 | `python -m unittest discover -s tests -t .` | Python 3.11 / 3.12 / 3.13 모두 OK | `evidence/unit-tests.txt` |
| 실제 HTTP 통합 E2E | `python tests/e2e/run_e2e.py` | T02~T05, T07~T21 PASS (서브 검사 110/110) | `evidence/e2e/`, `evidence/e2e-console.txt` |
| 화면 E2E (jsdom, 실제 서버) | `python tests/e2e/run_dom_e2e.py --node-modules <jsdom 폴더>` | T06, T22, T21 PASS (44/44) | `evidence/dom/`, `evidence/dom-console.txt` |
| 배포 번들 독립 실행 | `python tools/build_dist.py --check` 후 `python tests/e2e/run_dist_check.py` | 재현 가능, T23 PASS (18/18) | `evidence/dist/`, `evidence/dist-console.txt` |
| CodePlayground 준비 도구 | `tests/test_codeplayground_prep.py` (단위 시험에 포함) | 6개 OK | `evidence/unit-tests.txt` |

## 2. 통합 E2E 구성 (모두 실제 프로세스와 실제 HTTP)

- Provider: `provider-build`로 만든 정적 사이트를 `python -m http.server`로 `/CDEPilot0001/` 하위 경로에서 제공 (GitHub Pages 구조와 같음).
- Local PC: Provider에서 HTTP로 `.hcp`와 `.sha256`을 내려받고 체크섬을 비교.
- Relay: `python -m relay run` 프로세스. Manual 업로드와 Path Relay(허용 루트 안의 일반 폴더)로 반입.
- Client: `python -m client run` 프로세스. Relay가 HCP API로 업로드·검증·호환성·설치를 요청.
- 설치 단계 전에 Provider 프로세스를 종료(T20), 마지막에 Relay·Provider를 끈 채 Client를 재시작(T21).
- HTTP 기록: `http-transcript.jsonl` (인증 헤더는 `***`로 가림), 서버 로그: `*.server.log`.

## 3. 거절 시험 요약

| 시험 | 입력 | 기대 코드 | 결과 |
|---|---|---|---|
| T16 | 프로토콜 1.2, 2.0 매니페스트 | `E_PROTOCOL_UNSUPPORTED` | Relay 검증에서 멈추고 Client도 직접 거절(422), 상태 불변 |
| T17 | 설치본보다 낮은 Initial, 기준이 다른 Patch, 범위 밖 모듈 요구, 같은 모듈 재반입 | `E_PACKAGE_VERSION_INCOMPATIBLE`, `E_PATCH_BASE_INVALID`, `E_MODULE_VERSION_INCOMPATIBLE` | 거절, 상태 불변 |
| T18 | 손상 ZIP, 페이로드 변조, `.sha256`·기대 해시 불일치 | `E_PACKAGE_CORRUPT`, `E_CHECKSUM_MISMATCH` | Relay에서 차단, Client도 직접 거절 |
| T19 | Client에 직접 비호환 Initial·잘못된 Patch 기준 배포 | 422 `rejected` | 설치 레지스트리·파일 해시 불변, stage/activate 단계 없음 |
| 경로 | `/etc` 등 허용 루트 밖 Path Relay | `E_PATH_NOT_ALLOWED` | 거절 |
| 롤백 | 레지스트리 기록 실패를 강제(단위 시험) | `E_INSTALL_FAILED`, `recovered: true` | 이전 설치본 복원 |

## 4. 실행하지 못한 항목 (NOT RUN)

| 항목 | 이유 | 대체 검증 | UAT 처리 |
|---|---|---|---|
| 실제 브라우저(Chromium/Firefox 등) 화면 시험 | 이 환경에 브라우저가 없고, 브라우저 설치는 승인되지 않음 | jsdom으로 실제 서버에 대해 화면 스크립트·요청·오류 표시 검증 (레이아웃·렌더링은 미검증) | PO가 UAT 2·4·5·6단계에서 확인 |
| 실제 RDP `\\tsclient\D` Path Relay | 실제 RDP 세션 없음 | 같은 코드 경로를 일반 폴더로 검증, UNC 경로 판정은 단위 시험 | PO가 UAT 8단계에서 확인 |
| PKPilot0013 실제 빌드(`npm ci`, `vite build`)와 Pyodide 다운로드 | 프로젝트 의존성 설치는 승인 범위 밖 | 합성 Vite 빌드와 가짜 Pyodide tgz로 도구 전체 흐름 검증, 레슨 Material은 실제 체크아웃으로 생성 | PO가 UAT 1단계에서 HQ 빌드 PC로 수행 |
| CodePlayground의 실제 Python(WASM) 실행 | 위 두 가지에 의존 | 치환된 워커 주소가 `/apps/codeplayground/pyodide/`로 풀리는 것을 Node로 확인 | PO가 UAT 6단계에서 확인 |
| Windows에서 서버 실행 | Linux 환경만 사용 | 경로 처리(드라이브·UNC)는 단위 시험 | Cloud PC가 Windows면 UAT 4단계에서 확인 |

## 5. 결함과 조치 (개발 중 발견, 모두 수정 후 재시험)

| 결함 | 조치 |
|---|---|
| Relay 호환성 실패 메시지가 일반 문구만 보임 | 실패한 검사 항목과 이유를 함께 전달 |
| Manual 업로드에서 한글·공백 파일명 깨짐 | `X-HCP-File-Name`을 URL 인코딩·디코딩 |
| 명세의 설치 단계·레지스트리 설명이 코드와 다름 | 명세를 실제 동작에 맞춤 |
| Patch 샘플이 콘텐츠 엔진 버전을 실제로 바꾸지 않음 | 샘플 1.1.0이 콘텐츠 엔진 1.1.0을 싣도록 수정, 화면 E2E로 확인 |
