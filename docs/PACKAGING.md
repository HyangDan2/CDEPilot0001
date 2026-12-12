# 패키지 만들기 (HQ)

패키지는 `hcp-package.json`(패키지 정의)과 소스 폴더로 만든다.

```
python -m hcp build --spec <hcp-package.json> --out <출력 폴더> [--version X.Y.Z] [--source DIR] [--base-source DIR] [--patch-base X.Y.Z] [--hcp-version 1.0|1.1] [--created-at ISO시각]
python -m hcp verify <파일.hcp>          # 구조·Manifest·체크섬·사이드카 검사
python -m hcp inspect <파일.hcp>         # Manifest 출력
```

## 패키지 정의 필드

| 필드 | 설명 |
|---|---|
| `type` | `initial` / `patch` / `module` / `material` |
| `id`, `version`, `name`, `description`, `kind` | 패키지 식별 정보 (`kind`: material 종류, 예 `lesson`) |
| `source` | 패키지에 담을 폴더 (정의 파일 기준 상대 경로) |
| `base_source` | patch만: 기준 버전의 폴더. 두 폴더를 비교해 바뀐 파일과 삭제 파일을 계산 |
| `patch_base` | patch만: 기준 버전 |
| `supported_range` | 이 패키지로 교체할 수 있는 설치 버전 범위 |
| `requires` | `[{kind, id, service?, range}]` 설치 조건 |
| `modules` | initial·patch: 포함 모듈과 버전 |
| `install` | `entry`(진입 파일), `preserve`(교체 시 유지 경로, 1.1), module은 `service`·`path` |
| `exclude` | 제외할 경로 패턴 |
| `origin.provider`, `origin.source` | 출처 |

예시: `samples/demo-portal/*.json`, `samples/demo-theme-dark/hcp-package.json`, `samples/demo-lesson-intro/hcp-package.json`.

## 안전장치

- 기본 제외: `.git`, `node_modules`, `__pycache__` 등.
- 비밀정보 파일명(`.env`, `*.pem`, `*.key`, `id_rsa*`, `.npmrc`, `credentials*.json` …)이나 비밀 형식 문자열(개인키, 클라우드·GitHub·Slack 키 등)이 있으면 **패키지 생성을 거부**한다. 해당 파일을 소스에서 빼고 다시 만든다.
- 심볼릭 링크는 담지 않는다.
- 같은 입력과 `--created-at`이면 같은 바이트가 나온다.
