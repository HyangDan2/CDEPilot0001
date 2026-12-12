# HCP Provider

Provider는 정적 사이트이다. 서버 코드가 없으므로 GitHub Pages, 사내 웹서버, 파일 서버 등 어디에나 올릴 수 있다.

```
python -m hcp provider-build --packages <.hcp 폴더> --out site --projects projects.json --provider-name "HD HQ" --clean
```

- `site/`를 정적 호스팅의 임의 하위 경로에 그대로 올린다 (모든 링크가 상대 경로).
- `projects.json`: 프로젝트 표시 이름과 설명 (`samples/projects.json` 참고).
- 화면: 프로젝트 목록 → 프로젝트 릴리스(버전별 유형·파일 수·크기·Patch Base·다운로드) → 패키지 상세(Manifest 전체, `.hcp`·`.sha256` 다운로드).
  모듈·Material 카탈로그와 서비스 내장 모듈 버전도 홈에 나온다.
- 로컬에서 확인: `python -m http.server <포트> --directory site` 후 브라우저로 연다.
- 정적 레지스트리 형식: `spec/HCP-SPEC.md` §8.

Provider와 Client는 서로 통신하지 않는다. 사람이 내려받아 Relay로 옮긴다.
