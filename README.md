# CDEPilot0001 — HCP Reference Implementation

**HCP** (내부 명칭 HyangDan2 Colony Protocol, 대외 명칭 HyperDimensional Connection Protocol) 레퍼런스 구현.
폐쇄망 환경에서 HQ가 만든 서비스 패키지를 사람이 옮기고, 승인된 경로로 대상 서버에 설치·업데이트하는 프로토콜이다.

```
HD HQ ─ HCP Provider (정적 HTTP) ─▶ Local PC ─(수동/승인 경로)─▶ Cloud PC: HCP Relay ─(HCP API)─▶ AF Server: HCP Client
```

| 폴더 | 내용 |
|---|---|
| `spec/` | 규범 명세 [`HCP-SPEC.md`](spec/HCP-SPEC.md), [`manifest.schema.json`](spec/manifest.schema.json), [`API.md`](spec/API.md) |
| `hcp/` | Core: 버전·Manifest·패키지 검증·호환성 엔진·Packager·정적 레지스트리·CLI (`python -m hcp`) |
| `provider/` | Provider 정적 프론트엔드 |
| `relay/` | Relay 백엔드(Manual/Path Adapter, 공통 HCP API Connector)와 프론트엔드 |
| `client/` | Client 백엔드(표준 HCP API, 설치 엔진)와 프론트엔드 |
| `web-common/` | 공용 CSS (CDN 없음) |
| `samples/` | PoC 샘플 패키지 정의 (Initial / Patch / Module / Material) |
| `tests/` | 단위 테스트, 실제 HTTP E2E, jsdom UI E2E, 배포 번들 검증 |
| `tools/build_dist.py` | 독립 배포 번들 생성 (재현 가능) |
| `dist/` | 배포 번들: Provider / Relay / Client zip + `SHA256SUMS` |
| `docs/` | 설치·운영 가이드 |
| `uat/codeplayground/` | 첫 UAT(CodePlayground, PKPilot0013) 패키징 계획·도구·절차 |
| `qa/` | QA 보고서, 시험 증적, Engineering Closure Report |

## 빠른 시작

Python 3.11 이상만 있으면 된다 (외부 패키지 없음).

```
python -m unittest discover -s tests -t .        # 단위 테스트
python tests/e2e/run_e2e.py                       # Provider·Relay·Client 실제 HTTP 통합 시험
python tools/build_dist.py --check                # 배포 번들 생성 + 재현성 확인
python tests/e2e/run_dist_check.py                # 번들 독립 실행 확인
```

설치·운영: [`docs/OPERATIONS.md`](docs/OPERATIONS.md)
