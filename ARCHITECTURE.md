# ARCHITECTURE

## 폴더 구조
```
Edit_document/
├─ SPEC.md / ARCHITECTURE.md / PROGRESS.md   세션 규칙 문서 (새 세션은 이 3개만 읽고 시작)
├─ pyproject.toml          패키지 정보 + pytest 설정 (packs/*.yaml, samples/*/*.txt 포함)
├─ requirements.txt        앱 의존성 (버전 고정)
├─ requirements-dev.txt    개발·평가·시험판 의존성 (pytest, pandas, streamlit)
├─ .streamlit/config.toml  시험판 설정: 127.0.0.1 전용, 사용 통계 끔, 우드 톤 테마
├─ src/edit_document/
│  ├─ __init__.py          버전, 로컬 모드 안내 문구
│  ├─ __main__.py          CLI: (없음) / inspect FILE / analyze FILE... [--pack] [--json]
│  ├─ config.py            입력 제한값 Limits
│  ├─ log.py               안전 로그 log_event() — 본문·파일명 금지
│  ├─ models.py            데이터 모델 (아래)
│  ├─ reader.py            TXT/DOCX/PDF 읽기 + 제한 검사
│  ├─ splitter.py          장/문단/문장 분할 (Kiwi 또는 정규식)
│  ├─ domain.py            도메인 팩 스키마 DomainPack.from_dict()
│  ├─ engines.py           분석 엔진 인터페이스 Extractor / Judge + validate_facts
│  ├─ normalize.py         3단계 정리: 값 정규화(기간·비율·인원·금액·날짜·동의어), 대상 이름 통합
│  ├─ store.py             SQLite 메모리 DB FactStore + candidate_pairs() (4단계)
│  ├─ report.py            6단계 리포트 dict/JSON
│  ├─ feedback.py          [실제 모순]/[오탐] 기록, 내용 없는 통계 파일
│  ├─ pipeline.py          AnalysisSession — 1~6단계 연결
│  ├─ packs/               도메인 팩 YAML + load_pack / builtin_pack   (resume.yaml)
│  ├─ rules/               무료 로컬 엔진: RuleExtractor (2), RuleJudge (5)
│  ├─ samples/             체험용 가상 샘플 문서 (불일치를 심어 둠)
│  └─ evaluation/          평가 하니스 (개발 전용, pandas): inject.py, metrics.py
├─ app/streamlit_app.py    4단계 시험판 화면 (엔진 API만 사용)
├─ eval/
│  ├─ corpus/<domain>/<set>/*.txt + gold.yaml   깨끗한 문서 묶음 + 사람이 표시한 정답
│  ├─ run_eval.py          평가 실행 → eval/results/*.csv
│  ├─ results/             버전별 결과 CSV
│  └─ RESULTS.md           결과 기록·해석
└─ tests/                  pytest (fixtures/ 는 가상 문서만)
```

## 데이터 흐름 (`AnalysisSession`)
```
add_file / add_bytes / add_text
  ─read─▶ Document ─Splitter─▶ SplitDocument                       1. 분할
  ─Extractor.extract─▶ list[Fact] ─validate_facts─▶                2. 사실 추출 (+출력 검증)
  ─Normalizer.apply─▶ FactStore.add_facts                          3. 정리·저장
analyze()
  ─FactStore.candidate_pairs─▶ list[CandidatePair]                 4. 후보 추리기 (SQL)
  ─Judge.judge─▶ list[Verdict]                                     5. 판정
  ─build_report─▶ dict (JSON)                                      6. 리포트
```

## 데이터 모델 (`models.py`)
| 타입 | 핵심 필드 |
|---|---|
| `Document` | `doc_id`("D1"), `label`(표시 이름, 로그 금지), `fmt`, `text`(NFC·`\n` 정규화), `page_starts`(PDF) |
| `Location` | `doc_id`, `start`/`end`(text 글자 위치), `line`, `paragraph`, `sentence`, `chapter`, `chapter_title`, `page` — 번호는 1부터 |
| `Sentence` / `Paragraph` / `Chapter` / `SplitDocument` | 분할 결과. 첫 제목 앞 본문은 0번 장(서두), 제목이 없으면 `chapter=None` |
| `Fact` | `subject`, `attribute`(팩 attribute id), `value`(원문 값), `normalized`, `location`, `evidence`, `confidence`, `extractor`, `fact_id`, **`qualifier`**(측정 대상, 예: 성과 수치의 "비용"), **`value_start`/`value_end`**(값의 원문 위치). `key = (subject, attribute, qualifier or "")` |
| `CandidatePair` | `a`, `b`(각 값의 첫 등장), `a_others`/`b_others`(같은 값의 다른 등장), `cross_document` |
| `Verdict` | `label`(contradiction/change/consistent/unknown), `confidence` → `band`(high ≥0.8 / medium ≥0.5 / low), `reason`, `judge` |

불변식: `doc.text[loc.start:loc.end] == evidence`, `doc.text[value_start:value_end] == value` (엔진은 위치를 지어내지 않는다).

## 분석 엔진 인터페이스 (`engines.py`) — 고정
```python
class Extractor(ABC):
    name: str; uses_network: bool = False
    def extract(self, doc: SplitDocument, pack: DomainPack) -> list[Fact]

class Judge(ABC):
    name: str; uses_network: bool = False
    def judge(self, pairs: Sequence[CandidatePair], pack: DomainPack) -> list[Verdict]   # 입력 순서대로
```
- `AnalysisSession(local_only=True)`이면 `uses_network=True` 엔진은 `NetworkNotAllowed`로 거부. judge 생략 시 `RuleJudge`.
- 모든 엔진 출력은 `validate_facts()`를 통과해야 저장된다 (팩에 없는 항목, 범위 밖 위치, 값 위치 불일치, 빈 값, 신뢰도 범위 오류 제거).

## 도메인 팩 스키마 (`domain.py`) — 고정 (2a에서 선택 키 추가)
```yaml
schema: 1
id: resume                 # 소문자/숫자/_
name: 자소서·이력서
version: 1
description: ...
section_patterns: ['\d{1,2}\s?[.)]\s?[^\d\s].{0,35}']   # 장/항목 제목 줄 (기본 패턴에 추가, 40자 이하 줄만)
subject_patterns: ['''(?P<subject>[^'']{2,30}?)''\s?프로젝트']   # 대상 이름 찾기, (?P<subject>) 필수
default_subject: 지원자     # 대상을 못 찾았을 때 ("" 이면 그 사실은 버림)
subject_scope: chapter      # 언급된 대상이 이어지는 범위: sentence|paragraph|chapter|document
change_cues: [연장, 변경, 목표]   # 근거 문장에 있으면 '정상적인 변화' 후보
attributes:
  - id: period
    label: 기간
    value_type: duration    # text|number|percent|duration|date|money|quantity
    change_allowed: false   # true면 모순 신뢰도 × 0.6
    qualifier: preceding_word   # 선택: 값 앞 단어(조사 제거)를 측정 대상으로. 패턴의 (?P<qualifier>)가 우선
    patterns: ['(?P<value>\d+\s?개월)']   # (?P<value>) 필수, (?P<subject>) 선택
    synonyms: {리더: 팀장}  # 이 항목 전용 값 동의어 (전체 synonyms 보다 우선)
synonyms: {석 달: 3개월}    # 전체 공통 값 동의어 (공백 차이 무시, 값 전체 일치)
aliases: {프로젝트 A: [A 프로젝트]}   # 대상 이름 통합
notices: []                 # 화면 안내 문구 (계약서: "참고용 불일치 표시이며 법률 자문이 아닙니다")
```
알 수 없는 키는 오류(오타 방지). 로더 `packs.load_pack(path)` = `yaml.safe_load` → `DomainPack.from_dict`.

## 규칙 엔진 (`rules/`)
- **RuleExtractor**: 문장마다 팩 정규식 적용. 대상은 ① 패턴의 subject → ② 같은 문장 언급(값 앞 1.0 / 값 뒤 0.9) → ③ 범위 안 직전 언급 0.85 → ④ 같은 문단 뒤쪽 언급 0.7 → ⑤ default_subject 0.5 순서로 정하고 그 값을 신뢰도로 쓴다.
- **RuleJudge**: 같은 문장 → unknown(0.3×) / 기간 ±10% → consistent / change_cues → change(0.6×) / 그 외 contradiction (숫자 0.95×, 글 0.85×, 어림 표현 ×0.7, change_allowed ×0.6).

## 정규화 값 형식 (`normalize.py`)
duration `P90D`(개월=30·년=365·주=7일) · percent `30%` · number/quantity `5` · money `12000000원` · date `2023-03(-05)` · text 동의어 적용 후 소문자. 해석 실패 시 `None`(원문 값으로 비교). 대상 이름은 공백·대소문자 무시하고 세션에서 처음 나온 표기로 통일.

## 리포트 JSON (`report.py`, schema 1)
`{schema, app_version, mode, notice, pack{id,name,version,notices}, documents[], summary{documents,facts,subjects,candidates,contradictions,changes,unknown,consistent,contradictions_by_band}, findings[{id,key,label,confidence,band,subject,attribute,attribute_label,qualifier,cross_document,reason,judge,a,b}]}`
`a`/`b` = `{fact_id,value,normalized,evidence,doc_id,where,location{…,value_start,value_end},also_at[]}`. 정렬: 모순(신뢰도 높은 순) → 보류 → 변화. **원문 근거 문장 포함** → 내보내기 전 경고.

## 통계 파일 (`feedback.py`)
`{schema, app_version, date, total, false_positive_rate, rows[{pack, attribute, engine_label, band, cross_document, user_verdict, count}]}` — 대상·값·문장·파일명 없음.

## 입력 제한 (`config.Limits`)
파일 20MB · PDF 1000쪽 · DOCX 압축 해제 100MB/내부 파일 2000개 · 텍스트 200만 자 · 읽기 60초. Streamlit 업로드 20MB.

## 로그 (`log.py`)
앱 코드는 `logging`을 직접 쓰지 않고 `log_event(event, **fields)`만 쓴다. 필드는 숫자·불리언·짧은 영문 식별자만 허용. 이벤트: `read.done/error`, `split.done`, `ingest.done`, `analyze.done`.

## 평가 (`evaluation/`, `eval/`)
gold.yaml(사람이 표시한 사실)에서 같은 키가 2번 이상 나오는 값 하나를 바꿔 모순을 심는다 → 탐지율/정밀도/오탐. gold 없으면 auto 모드(추출 결과에서 선택, 과대평가 주의). 오탐 = 삽입도 `known_inconsistencies`도 아닌 '모순' 판정.
