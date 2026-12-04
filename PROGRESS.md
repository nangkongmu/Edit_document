# PROGRESS

## 완료
### Phase A · 0단계 준비 (2026-12-04)
- 저장소 골격, `.venv`(Python 3.12), 의존성 고정(`requirements*.txt`), `pyproject.toml`(pytest 설정, 편집 설치)
- 규칙 문서 SPEC / ARCHITECTURE / PROGRESS
- 완료 기준: `tests/test_smoke.py` 통과, `python -m edit_document` 실행 ✅

### Phase A · 1단계 엔진 뼈대 (2026-12-04)
- `models.py` 데이터 모델 (Document, Location, Sentence/Paragraph/Chapter, Fact, CandidatePair, Verdict)
- `reader.py` TXT(UTF-8/UTF-16/CP949) · DOCX(문단+표, 압축 폭탄 방어) · PDF(페이지 위치) + 크기·페이지·길이·시간 제한
- `splitter.py` 장 제목 감지, 줄=문단, Kiwi/정규식 문장 분리, 글자 위치 보존
- `domain.py` 도메인 팩 스키마 + 검증, `engines.py` Extractor/Judge 인터페이스 + 로컬 모드 보증 + 출력 검증
- `store.py` SQLite 메모리 DB, `pipeline.py` AnalysisSession(1~3단계 연결), `log.py` 본문 금지 로그
- 완료 기준: `tests/test_pipeline.py::test_sample_document_to_facts` (샘플 문서 → Fact 저장·조회) 통과 ✅
- 전체 테스트 43개 통과. 실제 한글 PDF(기획서 14쪽) 읽기·분할 확인: 17,687자, 문장 561개, 로그에 본문 없음.

## 다음 할 일 — 2a 자소서 추출
1. `src/edit_document/packs/resume.yaml` 작성 + YAML 로더 `load_pack(path)` (`yaml.safe_load` → `DomainPack.from_dict`)
2. 규칙 추출기 `RuleExtractor(Extractor)`: 팩 정규식 적용, 기간·수치(%·명·건)·역할·소속·기술
3. 자소서 대상(프로젝트명) 찾기 규칙: 항목 제목/문단 첫 언급/따옴표 이름 등
4. 샘플 자소서 2~3개(가상 인물)를 `tests/fixtures/`에 작성
- 완료 기준(2단계 전체): 샘플 자소서 2~3개에서 심은 불일치를 찾는 테스트 통과

## 알려진 문제 / 메모
- PDF는 줄바꿈이 문단 중간에도 들어가서 "줄=문단" 규칙이면 문단이 잘게 쪼개진다. 문장 위치는 정확하지만 문단 번호는 PDF에서 부정확. → 필요하면 2단계 이후 PDF 전용 문단 병합 규칙 추가.
- 기본 장 제목 패턴이 표의 첫 칸 "3장 …" 같은 줄도 제목으로 잡을 수 있다 (기획서 PDF에서 2건). 소설 팩(5단계)에서 패턴을 다듬는다.
- 읽기 제한 시간은 페이지 사이에서만 확인한다 (한 페이지 안의 무한 처리는 못 끊음) → 6단계 보안 점검에서 별도 프로세스·타임아웃 검토.
- Kiwi 첫 로딩 약 1초. GUI 단계에서 백그라운드 미리 로딩 고려.
- 테스트용 PDF 생성기는 ASCII만 지원 (한글 PDF는 실제 파일로 수동 확인).
- `tests/helpers.py`의 `PatternExtractor`는 테스트 전용 최소 구현이다. 2a의 `RuleExtractor`로 대체하지 말고 별도로 작성.
