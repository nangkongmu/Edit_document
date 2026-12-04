# 작업 규칙 (기획서 13-3)

- 세션 시작 시 `SPEC.md`, `ARCHITECTURE.md`, `PROGRESS.md`를 먼저 읽는다.
- 한 세션 = 한 단계. 범위를 넘는 작업은 하지 않는다.
- 끝나면 `.venv\Scripts\python -m pytest` 실행 → `PROGRESS.md` 갱신 → 커밋.
- `engines.py`의 Extractor/Judge 인터페이스와 `domain.py`의 팩 스키마는 고정. 바꿔야 하면 ARCHITECTURE.md도 함께 고친다.
- 로그는 `log_event()`만 사용. 본문·파일명·경로·API 키를 로그나 오류 메시지에 넣지 않는다.
- 로컬 모드 코드에서 네트워크 요청 금지. 실제 개인 문서를 fixtures에 넣지 않는다.
- 사용자와의 대화·문서는 한국어.
