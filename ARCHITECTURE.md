# ARCHITECTURE

## 폴더 구조
```
Edit_document/
├─ SPEC.md / ARCHITECTURE.md / PROGRESS.md   세션 규칙 문서 (새 세션은 이 3개만 읽고 시작)
├─ pyproject.toml          패키지 정보 + pytest 설정
├─ requirements.txt        앱 의존성 (버전 고정)
├─ requirements-dev.txt    개발·테스트 의존성
├─ src/edit_document/
│  ├─ __init__.py          버전, 로컬 모드 안내 문구
│  ├─ __main__.py          CLI 진입점 (python -m edit_document)
│  ├─ config.py            입력 제한값 Limits
│  ├─ log.py               안전 로그 log_event() — 본문·파일명 금지
│  ├─ models.py            데이터 모델 (아래)
│  ├─ reader.py            TXT/DOCX/PDF 읽기 + 제한 검사
│  ├─ splitter.py          장/문단/문장 분할 (Kiwi 또는 정규식)
│  ├─ domain.py            도메인 팩 스키마 DomainPack.from_dict()
│  ├─ engines.py           분석 엔진 인터페이스 Extractor / Judge
│  ├─ store.py             SQLite 메모리 DB FactStore
│  └─ pipeline.py          AnalysisSession — 단계 연결
└─ tests/
   ├─ fixtures/            샘플 문서 (직접 쓴 예시만. 실제 개인 문서 금지)
   ├─ helpers.py           테스트용 추출기·팩, DOCX/PDF 생성기
   └─ test_*.py
```
예정: `src/edit_document/packs/*.yaml` (도메인 팩, 2a), `rules/` (규칙 추출기·판정기, 2a~2c), `report.py` (2c), `eval/` (3), `app_streamlit.py` (4).

## 데이터 흐름
```
파일 ─read_document─▶ Document(doc_id, label, fmt, text, page_starts)
     ─Splitter.split─▶ SplitDocument(chapters, paragraphs[sentences])
     ─Extractor.extract─▶ list[Fact] ─validate_facts─▶ 정리(별칭 통합) ─▶ FactStore
     ─(2c) 후보 쿼리─▶ CandidatePair ─Judge.judge─▶ Verdict ─▶ 리포트 JSON
```

## 데이터 모델 (`models.py`)
| 타입 | 핵심 필드 |
|---|---|
| `Document` | `doc_id`("D1"), `label`(표시 이름, 로그 금지), `fmt`, `text`(NFC·`\n` 정규화), `page_starts`(PDF) |
| `Location` | `doc_id`, `start`/`end`(text 글자 위치), `line`, `paragraph`, `sentence`, `chapter`, `chapter_title`, `page` — 번호는 모두 1부터 |
| `Sentence` / `Paragraph` / `Chapter` / `SplitDocument` | 분할 결과. 첫 제목 앞 본문은 0번 장(서두), 제목이 없으면 `chapter=None` |
| `Fact` | `subject`, `attribute`(팩의 attribute id), `value`(원문 값), `normalized`(2b), `location`, `evidence`, `confidence`, `extractor`, `fact_id` |
| `CandidatePair` | `a`, `b` |
| `Verdict` | `label`(contradiction/change/consistent/unknown), `confidence` → `band`(high ≥0.8 / medium ≥0.5 / low) |

불변식: `doc.text[loc.start:loc.end] == evidence` (엔진은 위치를 지어내지 않는다).

## 분석 엔진 인터페이스 (`engines.py`) — 고정
```python
class Extractor(ABC):
    name: str; uses_network: bool = False
    def extract(self, doc: SplitDocument, pack: DomainPack) -> list[Fact]

class Judge(ABC):
    name: str; uses_network: bool = False
    def judge(self, pairs: Sequence[CandidatePair], pack: DomainPack) -> list[Verdict]
```
- `AnalysisSession(local_only=True)`이면 `uses_network=True` 엔진은 `NetworkNotAllowed`로 거부.
- 모든 엔진 출력은 `validate_facts()`를 통과해야 저장된다 (팩에 없는 항목, 범위 밖 위치, 빈 값, 신뢰도 범위 오류 제거).

## 도메인 팩 스키마 (`domain.py`) — 고정
```yaml
schema: 1                 # 선택
id: resume                # 소문자/숫자/_
name: 자소서·이력서
version: 1
description: ...
section_patterns: ['\d+\.\s*.{1,30}']    # 장/항목 제목 줄 패턴 (기본 패턴에 추가)
attributes:
  - id: period
    label: 기간
    value_type: duration  # text|number|percent|duration|date|money|quantity
    change_allowed: false # true면 값 변화가 '정상적인 변화'일 수 있음
    patterns: ['(?P<subject>...)?...(?P<value>\d+\s*개월)']   # value 그룹 필수
    synonyms: {석 달: 3개월}
synonyms: {}              # 전체 공통 값 표기 통합
aliases: {프로젝트 A: [A 프로젝트]}       # 대상 이름 통합
notices: []               # 화면 안내 문구
```
알 수 없는 키는 오류(오타 방지). 로더는 `DomainPack.from_dict(yaml.safe_load(...))`.

## 저장소 (`store.py`)
- `FactStore()` = SQLite `:memory:` 전용. 파일 경로를 주면 거부 (평문 DB 금지, 암호화 단계에서 해제).
- 테이블 `documents(seq, doc_id, label, fmt, chars)`, `facts(...Location 필드 펼침)`, 인덱스 `(subject, attribute)`.
- 원문 전체는 저장하지 않음. `facts()`는 문서 올린 순서 → 본문 위치 순서로 정렬.

## 입력 제한 (`config.Limits`)
파일 20MB · PDF 1000쪽 · DOCX 압축 해제 100MB/내부 파일 2000개 · 텍스트 200만 자 · 읽기 60초.
제한 시간은 페이지/문단 사이에서 확인한다 (pypdf 한 페이지 처리 중에는 끊지 못함 — 6단계 보안 점검에서 재검토).

## 로그 (`log.py`)
앱 코드는 `logging`을 직접 쓰지 않고 `log_event(event, **fields)`만 쓴다. 필드는 숫자·불리언·짧은 영문 식별자(`[A-Za-z0-9_.-]{1,32}`)만 허용 → 한글 본문·경로는 `UnsafeLogValue`. `setup_logging()` 전에는 출력 없음. 파일 로그 없음.
