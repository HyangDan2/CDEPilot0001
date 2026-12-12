# CodePlayground(PKPilot0013) HCP 패키징·포팅 계획

첫 UAT 대상인 CodePlayground를 HCP 패키지로 만들어 폐쇄망 AF Server에 올리는 계획이다.
조사 대상: `HyangDan2/PKPilot0013` 커밋 `b6e72698fe6294a7e6bdb96cf6d86f381cbc8744` (읽기 전용으로 조사했고 저장소와 환경은 바꾸지 않았다).

## 1. 조사 결과

| 항목 | 내용 | HCP에 주는 영향 |
|---|---|---|
| 형태 | Vite 6 + React 19 + TypeScript 정적 웹앱, `package.json` 버전 2.2.0 | 빌드 결과(`dist/`)가 그대로 HCP 서비스 페이로드가 된다. 서버 코드 없음 |
| 기준 경로 | `vite.config.ts`의 `base: '/PKPilot0013/'` (GitHub Pages용) | 빌드할 때 `--base ./`로 덮어써서 `/apps/codeplayground/` 아래에서 동작하게 한다. 저장소 파일은 바꾸지 않는다 |
| 라우팅 | 라우터 없음, 상태는 `localStorage` | 하위 경로에서 그대로 동작. 상태는 AF 주소(origin) 기준으로 저장된다 |
| Python 실행 | `src/tracks/python/pyodide.worker.ts`가 `https://cdn.jsdelivr.net/pyodide/v0.28.3/full/`에서 `importScripts`와 `loadPyodide({indexURL})`로 Pyodide를 받음 | **폐쇄망에서 동작 불가.** Pyodide 0.28.3 코어 파일을 패키지 안(`pyodide/`)에 넣고 빌드 결과의 CDN 주소를 그 폴더로 바꾼다 |
| Pyodide 패키지 | `loadPackage`/`micropip` 사용 없음, 레슨은 `json`과 내장 `llm_client`만 import | 코어 파일 6개(`pyodide.js`, `pyodide.mjs`, `pyodide.asm.js`, `pyodide.asm.wasm`, `python_stdlib.zip`, `pyodide-lock.json`)만 있으면 된다 |
| 레슨 | `src/lessons/*.md` 8개를 `import.meta.glob(..., {eager:true})`로 빌드 때 앱에 넣음 | 레슨은 서비스 안에 이미 들어 있다. 별도 Material 패키지로도 만들 수 있지만, 현재 앱은 실행 중에 외부 레슨을 읽지 않는다(아래 한계 1) |
| 외부 링크 | 포털 메뉴의 `hyangdan2.github.io`/GitHub 링크, `index.html`의 canonical·og 메타 | 누르기 전에는 아무것도 받지 않는다. 폐쇄망에서는 눌러도 열리지 않을 뿐 기능 영향 없음 |
| 영수증 레슨 | `RECEIPT_PHOTO_URL`이 GitHub Pages의 `receipt.jpg`를 가리킴 | Live LLM 모드에서만 쓰인다. 폐쇄망 UAT 범위 밖(한계 2) |
| Live LLM | 사용자가 입력한 LLM Base URL로 요청 | 기본 모드(모의 응답)에는 영향 없음. 폐쇄망 LLM 연결은 UAT 범위 밖 |
| 웹 매니페스트 | `public/manifest.json`의 `start_url: "./"` | 상대 경로라 수정 불필요 |
| 글꼴·CSS | Google Fonts·외부 `@import` 없음 | 수정 불필요 |

## 2. 패키지 구성

| 패키지 | 종류 | ID / 버전 | 내용 | 호환성 |
|---|---|---|---|---|
| CodePlayground 2.2.0 | Initial | `codeplayground` 2.2.0 | `vite build --base ./` 결과 + `pyodide/` | 처음 설치, 또는 2.x(<2.2.0) 대체 |
| CodePlayground 2.2.1 | Patch | `codeplayground` 2.2.1, base 2.2.0 | 2.2.0과 달라진 파일만 | 설치본이 정확히 2.2.0일 때만 |
| CodePlayground lessons 1.0.0 | Material (`kind: lesson`) | `codeplayground-lessons` 1.0.0 | `src/lessons/*.md` 8개, `public/lessons/receipt.jpg`, `index.json` | 서비스 `codeplayground` `>=2.2.0 <3.0.0` 필요 |

서비스 매니페스트의 모듈 목록: `lesson-ide-shell`(앱 버전), `python-runtime`(Pyodide 버전 0.28.3), `git-runtime`(앱 버전).

Patch 2.2.1은 두 가지 중 하나로 만든다.
- **실제 변경 Patch:** PO가 고른 PKPilot0013의 더 새로운 커밋을 같은 방법으로 빌드해 2.2.0과 비교한다.
- **UAT 표식 Patch(기본):** 2.2.0과 같은 앱에 `hcp-uat-build.json` 한 파일만 추가한다. 앱 기능은 그대로이고, 파일 단위 Patch 경로(전달 → 호환성 → 원자적 교체 → 버전 2.2.1)를 확인하는 용도다.

## 3. 빌드 절차 (HQ 빌드 PC)

도구: `uat/codeplayground/prepare_codeplayground.py` (HCP 저장소 안, 표준 라이브러리만 사용).
필요한 것: Python 3.11+, Node.js 20+와 npm, npm 레지스트리 접속(빌드 PC에서만).

```
git clone https://github.com/HyangDan2/PKPilot0013 pkpilot0013          # 또는 기존 체크아웃
python uat/codeplayground/prepare_codeplayground.py all --checkout pkpilot0013 --work cp-work --version 2.2.0
python uat/codeplayground/prepare_codeplayground.py patch --work cp-work --base-version 2.2.0 --version 2.2.1 --app-version 2.2.0
python uat/codeplayground/prepare_codeplayground.py lessons --checkout pkpilot0013 --work cp-work --version 1.0.0
python -m hcp provider-build --packages cp-work/packages --projects uat/codeplayground/projects.json --out cp-site --provider-name "HD HQ" --clean
```

`all`이 하는 일:
1. 체크아웃을 `cp-work/src-2.2.0`으로 복사한다(`.git`, `node_modules` 제외). **원본 체크아웃은 읽기만 한다.**
2. 복사본에서 `npm ci` → `tsc --noEmit` → `vite build --base ./ --outDir cp-work/service-2.2.0`.
3. 빌드 결과에 고정된 Pyodide 버전(0.28.3)을 찾아 `npm pack pyodide@0.28.3`으로 받은 패키지에서 코어 파일 6개를 `service-2.2.0/pyodide/`에 넣는다. 이미 받아 둔 tgz는 `--pyodide-tarball`로 준다. 버전이 다르면 멈춘다.
4. 빌드된 JS의 `https://cdn.jsdelivr.net/pyodide/v0.28.3/full/`를 `new URL("../pyodide/", self.location.href).href`로 바꾼다. 워커가 `assets/`에 있으므로 `/apps/codeplayground/pyodide/`로 풀린다.
5. 외부 자원 검사(스크립트·스타일·이미지 src, CSS `url()`/`@import`, `importScripts`/`fetch`/`import()`, CDN 주소). 하나라도 남으면 패키지를 만들지 않고 멈춘다. 일반 링크와 메타 주소는 `scan-2.2.0.json`에 참고용으로 남긴다.
6. Initial 패키지 `cp-work/packages/codeplayground-2.2.0-initial.hcp`와 `.sha256`을 만든다.

이미 빌드한 `dist/`가 있으면 `--dist <폴더>`로 2단계를 건너뛸 수 있다.

## 4. 이 저장소에서 검증한 것과 하지 않은 것

검증함 (`tests/test_codeplayground_prep.py`):
- 합성한 Vite 빌드 결과와 가짜 Pyodide tgz로 `all` → `patch` → `lessons` 전체 흐름.
- CDN 주소의 세 가지 형태(큰따옴표, 작은따옴표, 템플릿 문자열) 치환, 그리고 Node에서 치환된 워커를 실행해 주소가 `/apps/codeplayground/pyodide/…`로 풀리는지 확인.
- 외부 자원이 남은 빌드와 버전이 다른 Pyodide는 패키지를 만들지 않음.
- 만든 Initial·Patch·Material을 Client 엔진이 설치·업데이트·Import하고, 서비스 없이 넣은 레슨은 거절함.
- 레슨 Material은 실제 PKPilot0013 체크아웃(`b6e7269`)의 `src/lessons`로 만들고 `hcp verify` 통과(8개 레슨, 10개 파일).

하지 않음 (UAT에서 PO가 수행):
- PKPilot0013의 실제 `npm ci`·`vite build`와 실제 Pyodide 다운로드. 프로젝트 의존성 설치는 이 세션의 승인 범위 밖이라 실행하지 않았다.
- 실제 브라우저에서 CodePlayground의 Python 실행(WASM 로딩) 확인.

## 5. 알려진 한계와 PO 결정이 필요한 사항

1. **레슨 Material의 화면 반영:** 현재 앱은 레슨을 빌드 때 넣으므로, Material로 반입한 레슨은 `/materials/codeplayground-lessons/`에서 파일로 제공될 뿐 앱 화면에 자동으로 나타나지 않는다. 앱이 실행 중에 Material을 읽게 하려면 PKPilot0013 변경이 필요하며, 이번 작업 범위(저장소 수정 금지) 밖이다.
2. **영수증 레슨의 사진 주소:** Live LLM 모드에서 GitHub Pages 주소를 쓴다. 폐쇄망에서 Live LLM을 쓰려면 앱 변경이 필요하다.
3. **localStorage:** 학습 진행 상태는 AF 주소 기준으로 저장된다. GitHub Pages에서 쌓은 진행 상태는 넘어오지 않는다.
4. **패키지 크기:** Pyodide 코어 때문에 Initial이 수십 MB가 된다(HCP 한도 2 GiB 안).
