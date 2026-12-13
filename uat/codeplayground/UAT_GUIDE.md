# CodePlayground 첫 UAT 가이드

대상: CodePlayground(PKPilot0013)를 HCP로 HD HQ → Local PC → Cloud PC(Relay) → AF Server(Client)에 올리는 첫 UAT.
준비 계획과 빌드 도구 설명은 [PLAN.md](PLAN.md), 설치는 [docs/OPERATIONS.md](../../docs/OPERATIONS.md)를 본다.
각 단계의 **기대 결과**와 다르면 그 자리에서 멈추고 단계 로그(Relay UI)와 배포 결과(Client UI)를 기록한다.

## 0. 사전 준비

| 위치 | 준비 |
|---|---|
| HQ 빌드 PC | Python 3.11+, Node.js 20+와 npm, PKPilot0013 체크아웃, 이 저장소 `beta` |
| 정적 호스팅 | Provider 사이트를 올릴 곳(GitHub Pages 또는 사내 정적 서버) |
| Local PC | 브라우저, Cloud PC로 RDP 접속(드라이브 리디렉션으로 D: 공유) |
| Cloud PC | Python 3.11+, `hcp-relay-0.1.0.zip` 압축 해제, `relay.json` |
| AF Server | Python 3.11+, `hcp-client-0.1.0.zip` 압축 해제, `client.json` |

Relay와 Client의 토큰은 `init-config`가 만든다. Client 토큰은 Relay의 Target `token_file`로 옮긴다.

## 1. Initial 패키지 생성 (HQ)

```
python uat/codeplayground/prepare_codeplayground.py all --checkout <PKPilot0013> --work cp-work --version 2.2.0
```
기대 결과: `rewrote N Pyodide CDN reference(s)`(N ≥ 1), 외부 자원 검사 통과, `cp-work/packages/codeplayground-2.2.0-initial.hcp` 생성.
`python -m hcp verify cp-work/packages/codeplayground-2.2.0-initial.hcp` → `"ok": true`.
같은 단계에서 Patch와 Material도 만들어 둔다(PLAN.md 3절의 `patch`, `lessons` 명령).

## 2. Provider 등록과 다운로드

```
python -m hcp provider-build --packages cp-work/packages --projects uat/codeplayground/projects.json --out cp-site --provider-name "HD HQ" --clean
```
`cp-site/`를 정적 호스팅에 올린다. 기대 결과: Provider 화면에 `HD2Lab CodePlayground`와 `CodePlayground lessons`가 보이고, 버전·종류·체크섬·매니페스트가 표시된다.

## 3. Local PC로 내려받기

Local PC 브라우저에서 Provider 화면을 열고 `codeplayground-2.2.0-initial.hcp`와 `.sha256`을 받는다(나중 단계용으로 Patch와 lessons도 받는다).
기대 결과: 받은 파일의 SHA-256이 화면과 `.sha256` 값과 같다.

## 4. Manual Relay

RDP로 Cloud PC에 접속해 Relay UI를 연다. 로그인 → Target `af-server` 연결 확인 → Manual 탭에서 `codeplayground-2.2.0-initial.hcp`를 끌어다 놓는다.
기대 결과: Relay 자체 검증 통과, 현재 버전 "미설치", 대상 버전 2.2.0.

## 5. AF 업로드와 설치

`호환성 확인` → `설치 요청`.
기대 결과: 단계 로그 relay-verify → connect → protocol → installed → upload → validate → compatibility → deploy → verify-installed 모두 성공, 작업 상태 `succeeded`. Client UI에 `codeplayground 2.2.0`과 모듈 3개가 보인다.

## 6. 실행

AF Server의 `http://<AF>:<포트>/apps/codeplayground/`를 브라우저로 연다.
기대 결과: 첫 화면이 뜨고, Python 레슨에서 코드를 실행하면 결과가 나온다. 브라우저 개발자 도구 Network 탭에 AF 외의 주소로 나간 요청이 없다(특히 `cdn.jsdelivr.net`). Relay와 Provider를 끈 뒤에도 같은 페이지가 동작한다.

## 7. Patch

Manual Relay로 `codeplayground-2.2.1-patch.hcp`를 올려 `업데이트 요청`.
기대 결과: 현재 2.2.0 → 대상 2.2.1, 작업 `succeeded`, Client UI 버전 2.2.1. 표식 Patch라면 `/apps/codeplayground/hcp-uat-build.json`이 2.2.1을 보여 준다. 같은 Patch를 다시 보내면 `E_PATCH_BASE_INVALID`로 거절되고 설치본은 그대로다.

## 8. Path Relay (`\\tsclient\D`)

Local PC의 `D:\HCP\Releases`에 받은 패키지를 두고, Cloud PC의 `relay.json`에 다음을 둔다.
```json
"path_relay": {"sources": ["\\\\tsclient\\D\\HCP\\Releases"], "allowed_roots": ["\\\\tsclient\\D\\HCP"]}
```
Relay UI의 Path 탭에서 경로를 확인하고 파일을 골라 진행한다.
기대 결과: 파일 목록이 보이고 선택한 패키지가 Manual과 같은 절차로 처리된다. RDP 드라이브 리디렉션이 꺼져 있으면 `E_PATH_UNAVAILABLE` 등으로 보고되고 우회하지 않는다.
**이 단계는 엔지니어링 시험에서 실제 RDP 없이 일반 경로로만 검증했다(실제 `\\tsclient\D`는 NOT RUN). UAT에서 처음 실제로 확인한다.**

## 9. Lesson Material Import

`codeplayground-lessons-1.0.0-material.hcp`를 Relay로 보내 `Import 요청`.
기대 결과: 작업 `succeeded`, Client UI의 Material 목록에 `codeplayground-lessons 1.0.0`, `/materials/codeplayground-lessons/index.json`에 레슨 8개.
알려진 한계: 현재 앱은 레슨을 빌드 때 넣으므로 Import한 레슨이 앱 화면에 바로 나타나지는 않는다(PLAN.md 5절 1).

## 10. 폐쇄망 버전 확인

1. Client UI에서 `codeplayground 2.2.1`, 모듈 버전, Material, 배포 이력을 확인한다.
2. 더 높은 프로토콜이나 맞지 않는 버전의 패키지(예: Initial 2.2.0을 2.2.1 위에)를 보내 거절되고 상태가 바뀌지 않는지 본다.
3. Relay·Provider를 끄고 AF Client를 재시작한 뒤 `/apps/codeplayground/`가 그대로 동작하는지 본다.

## 부록: 실제 브라우저 화면 캡처 (선택)

UAT 전에 세 화면이 실제 브라우저에서 어떻게 보이는지 확인하려면, 브라우저가 있는 PC에서 이 저장소의 스크립트를 실행한다.
샘플 패키지로 Provider·Relay·Client를 `127.0.0.1`에 띄우고, Chromium으로 각 화면을 조작하며 캡처한다.
Playwright와 Chromium은 이 캡처 스크립트에만 필요하며 HCP 실행에는 필요 없다.

```
pip install playwright
python -m playwright install chromium
python tests/e2e/capture_screens.py --out hcp-screens            # 창 없이 실행
python tests/e2e/capture_screens.py --out hcp-screens --headed   # 브라우저 창을 띄워 진행 과정 보기
```

결과: `hcp-screens/NN-<화면>.png` 20장 안팎, `summary.json`(단계별 ok/FAIL, 콘솔 오류, 외부 요청), `server-logs/`.
모든 단계가 통과하면 종료 코드 0이다. 서버만 띄워 직접 둘러보려면 `--serve`(주소와 토큰을 출력, Ctrl+C로 종료).

## PO 확인 항목 요약

| 번호 | 확인 | 엔지니어링 시험에서의 상태 |
|---|---|---|
| U1 | 실제 PKPilot0013 빌드와 Pyodide 반입 | 도구는 합성 빌드로 검증, 실제 빌드 NOT RUN |
| U2 | 실제 브라우저에서 Provider·Relay·Client 화면 | jsdom으로 검증, 실제 브라우저 NOT RUN |
| U3 | 실제 브라우저에서 CodePlayground Python 실행(WASM) | NOT RUN |
| U4 | 실제 RDP `\\tsclient\D` Path Relay | NOT RUN (일반 경로는 PASS) |
| U5 | 단계 1~10 전체 흐름 | 데모 패키지로 실제 HTTP E2E PASS |
