# Engineering Closure Report — WO-HCP-0001

- 저장소: `HyangDan2/CDEPilot0001`, 브랜치 `beta`
- 시험한 코드 커밋: `e4c55c64508a0bd8807a772db53d207260cd0e05` (이후 커밋은 `qa/` 보고서와 증적만 추가)
- 판정 규칙: 실제로 실행해 통과한 것만 PASS. 실행하지 않은 부분은 NOT RUN으로 따로 적는다.

## 1. Engineering Gate T01–T24

| ID | 항목 | 판정 | 근거 |
|---|---|---|---|
| T01 | 명세와 매니페스트 | PASS | `spec/HCP-SPEC.md`, `spec/manifest.schema.json`, `spec/API.md`; 매니페스트 검증 단위 시험 |
| T02 | Initial/Patch 생성·검증 | PASS | E2E 6/6, 단위 시험 |
| T03 | Module/Material 생성·검증 | PASS | E2E 6/6 |
| T04 | Provider 정적 빌드 | PASS | E2E 11/11 |
| T05 | Provider HTTP 다운로드 | PASS | E2E 9/9 |
| T06 | Provider 프론트엔드 | PASS (jsdom) / 실제 브라우저 NOT RUN | 화면 E2E 12/12 |
| T07 | Relay 단독 실행 | PASS | E2E 7/7 |
| T08 | Manual Relay E2E | PASS | E2E 5/5, 화면 E2E(끌어다 놓기) |
| T09 | Path Relay E2E | PASS (일반 경로) / 실제 `\\tsclient\D` NOT RUN | E2E 9/9 |
| T10 | Client 단독 실행 | PASS | E2E 9/9 |
| T11 | Relay↔Client 실제 HTTP | PASS | E2E 2/2, HTTP 기록 |
| T12 | Initial 설치 | PASS | E2E 3/3 |
| T13 | Patch 업데이트 | PASS | E2E 3/3 |
| T14 | Module/Material Import | PASS | E2E 6/6 |
| T15 | 하위 호환 | PASS | 프로토콜 1.0 패키지 설치, E2E 3/3 |
| T16 | 상위 프로토콜 REJECT | PASS | E2E 6/6 |
| T17 | 패키지·모듈 비호환 REJECT | PASS | E2E 5/5 |
| T18 | 손상 패키지 REJECT | PASS | E2E 6/6 |
| T19 | 상태 보존 | PASS | E2E 6/6, 롤백 단위 시험 |
| T20 | Provider 연결 없이 설치 | PASS | Provider 프로세스 종료 후 설치·Import |
| T21 | 설치 서비스 독립 실행 | PASS | Relay·Provider 종료, Client 재시작 후 제공; 서비스 페이지 스크립트 실행(jsdom) |
| T22 | 전체 프론트엔드 브라우저 E2E | PASS (jsdom, 실제 서버) / 실제 브라우저 NOT RUN | 화면 E2E 31/31, 외부 요청 0건, 스크립트 오류 0건 |
| T23 | 독립 배포 산출물 | PASS | 번들 재현성 확인, 저장소 없이 번들끼리 전달·설치 18/18 |
| T24 | 첫 프로젝트 UAT 준비 | PASS (준비물과 도구 검증) / 실제 CodePlayground 빌드 NOT RUN | `uat/codeplayground/`, 준비 도구 시험 6개 |

요약: 24개 항목 모두 실행한 범위에서 PASS. 실제 브라우저(T06, T22), 실제 RDP 경로(T09), 실제 CodePlayground 빌드(T24)는 NOT RUN이며 UAT에서 PO가 확인한다.

## 2. 범위 확인

- 구현함: Provider(정적, GitHub Pages 호환), Relay(Manual·Path 어댑터, 공통 HCP API 커넥터, Supervisor 명시 동작만), Client(HCP API, 원자적 설치·롤백, 설치 서비스 독립 제공), 4가지 패키지 종류, 프로토콜 1.0/1.1, fail-closed 호환성.
- 하지 않음(작업 지시서 범위 밖): Node N, 재귀 연합, Client→Provider 승격, 자동 재공급·동기화, Control Tower, 서비스 탐색, 고급 PKI, 의존성 해석기, 원격 실행, Web-HQ/Server-HQ 연동, AF 직접 배포, R1.0 릴리스, 운영 환경 포팅.
- 지키는 원칙: CDN 없음, 외부 패키지 없음(Python 표준 라이브러리), 설정 외부화, 경로 이탈 차단, 패키지 비밀 거부, 패키지 내용 자동 실행 없음.
- PKPilot0013 저장소와 환경은 읽기만 했다.

## 3. 알려진 한계

1. 인증은 공유 토큰 하나(Relay, Client 각각)다. 사용자 계정·권한 분리는 없다.
2. 패키지 서명(PKI)은 없다. 무결성은 SHA-256과 매니페스트 다이제스트로 확인한다.
3. Client는 서비스를 정적 파일로만 제공한다. 서버 프로세스가 필요한 서비스는 대상이 아니다.
4. Patch는 파일 단위다. 큰 파일 하나가 바뀌면 그 파일 전체가 실린다.
5. CodePlayground 레슨 Material은 반입·제공되지만, 현재 앱은 레슨을 빌드 때 넣으므로 화면에 자동 반영되지 않는다(`uat/codeplayground/PLAN.md` 5절).

## 4. 다음 단계 (PO)

`uat/codeplayground/UAT_GUIDE.md`의 10단계와 NOT RUN 항목(U1~U4) 확인.
