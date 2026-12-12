# ARCHITECTURE

## 폴더 구조
```
Edit_document/
├─ SPEC.md / ARCHITECTURE.md / PROGRESS.md   세션 규칙 문서 (새 세션은 이 3개만 읽고 시작)
├─ pyproject.toml          패키지 정보 + pytest 설정 (packs/*.yaml, samples/*/*.txt 포함)
├─ requirements.txt        앱 의존성 (버전 고정, PySide6_Essentials 포함)
├─ requirements-dev.txt    개발·평가·시험판·빌드 의존성 (pytest, pandas, streamlit, pyinstaller)
├─ .streamlit/config.toml  시험판 설정: 127.0.0.1 전용, 사용 통계 끔, 우드 톤 테마
├─ src/edit_document/
│  ├─ __init__.py          버전, 로컬 모드 안내 문구
│  ├─ __main__.py          CLI: (없음) / inspect FILE / analyze FILE... [--pack] [--json]
│  ├─ config.py            입력 제한값 Limits
│  ├─ log.py               안전 로그 log_event() — 본문·파일명 금지
│  ├─ models.py            데이터 모델 (아래)
│  ├─ reader.py            TXT/DOCX/PDF 읽기 + 제한 검사 (DOCX·PDF 해석은 작업 프로세스에서, 제한 시간 넘으면 종료)
│  ├─ _parse_worker.py     DOCX·PDF 해석 작업 프로세스 (stdin: JSON 머리 + 바이트 → stdout: JSON). 6단계
│  ├─ netguard.py          네트워크 차단 장치 (감사 훅으로 소켓 연결·주소 찾기 거부). 7단계. BYOK 허용 범위 allow_hosts() 8단계
│  ├─ claude.py            Claude 엔진 ClaudeExtractor / ClaudeJudge (BYOK). 네트워크를 쓰는 유일한 모듈. 8단계
│  ├─ keystore.py          API 키 보관 (keyring = Windows 자격 증명 관리자에만). 8단계
│  ├─ splitter.py          장/문단/문장 분할 (Kiwi 또는 정규식)
│  ├─ domain.py            도메인 팩 스키마 DomainPack.from_dict()
│  ├─ engines.py           분석 엔진 인터페이스 Extractor / Judge + validate_facts
│  ├─ normalize.py         3단계 정리: 값 정규화(기간·비율·인원·금액·날짜·동의어), 대상 이름 통합
│  ├─ store.py             SQLite 메모리 DB FactStore + candidate_pairs() (4단계)
│  ├─ report.py            6단계 리포트 dict/JSON
│  ├─ feedback.py          [실제 모순]/[오탐] 기록, 내용 없는 통계 파일
│  ├─ pipeline.py          AnalysisSession — 1~6단계 연결 (characters= 등장인물 목록)
│  ├─ characters.py        5a 등장인물: 자동 찾기(Kiwi NNP + 쪼개지는 이름 보조 규칙 + "인물: X" 목록, 문서 합산), GUI 입력 해석, 팩에 이름 채우기
│  ├─ packs/               도메인 팩 YAML + load_pack / builtin_pack   (resume.yaml, novel.yaml)
│  ├─ rules/               무료 로컬 엔진: RuleExtractor (2), RuleJudge (5)
│  ├─ samples/             체험용 가상 샘플 문서 (불일치를 심어 둠). '_' 로 시작하는 파일은 문서 아님 (novel/_characters.txt)
│  └─ evaluation/          평가 하니스 (개발 전용, pandas): inject.py, metrics.py
├─ app/
│  ├─ desktop.py           7단계 진입점 (설치 파일도 이것으로): 화면 / --edit-document-parse-worker / --self-check
│  ├─ qt_app.py            7단계 최종 화면 (PySide6): 새 분석 → 모순 리포트 → 추출 정보, 분석은 QThread
│  ├─ analysis.py          화면용 분석 실행·추출 정보 계산 (Qt 없음, 설치 확인 모드와 공유)
│  └─ streamlit_app.py     4단계 시험판 화면 (개발용으로 남김)
├─ installer/
│  ├─ EditDocument.spec    PyInstaller 설정 (onedir, 콘솔 없음, Kiwi 모델 동봉, Qt 네트워크 DLL 제외)
│  ├─ build.ps1            설치 파일 만들기 → dist\EditDocument\, zip, (Inno Setup 있으면) setup.exe
│  └─ EditDocument.iss     Inno Setup 스크립트 (관리자 권한 없이 사용자 폴더에 설치)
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
  ─read─▶ Document ─(name_detection 팩이면 count_names 를 세션 합계에 더함 → pick_names → apply_characters)─▶
  ─Splitter─▶ SplitDocument                                         1. 분할
  ─Extractor.extract─▶ list[Fact] ─validate_facts─▶                2. 사실 추출 (+출력 검증)
  ─Normalizer.apply─▶ (resolve_scene_times) ─▶ FactStore.add_facts  3. 정리·저장
analyze()
  ─(앞 문서를 넣은 뒤 이름이 늘었으면 모든 문서에서 사실을 다시 뽑음: delete_facts → 2·3단계)─▶
  ─FactStore.candidate_pairs(timeline, progression)─▶ list[CandidatePair]   4. 후보 추리기 (SQL)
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
| `CandidatePair` | `a`, `b`(각 값의 첫 등장), `a_others`/`b_others`(같은 값의 다른 등장), `cross_document`, **`sequence`**(5단계: 이 쌍의 모든 등장 + 그 사이 시간 흐름 사실을 읽는 순서대로) |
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

## Claude 엔진 (8단계 BYOK, `claude.py`) — 인터페이스는 위 그대로
- `ClaudeJudge(client)`(판정만·추출까지) / `ClaudeExtractor(client)`(추출까지). 모델 `claude-opus-5-5`, adaptive thinking, effort medium,
  구조화 출력(JSON 스키마), 거절 시 서버 대체 모델(`fallbacks="default"`). 클라이언트는 사용자 키로 `make_client()` (certifi 인증서 고정, 환경 변수·redirect 무시).
- **보내기 전 확인**: `plan()`/`pending_plan()` → `SendPlan`(요청·문장·문단·글자·토큰·예상 비용, SPEC 문구 `notice()`) → 화면 확인 →
  `approve(plan)` 이 요청 지문(SHA-256)만 허용 → `judge()`/`extract()` 는 허용된 요청만 보내고, 하나라도 없으면 아무것도 보내지 않고 `SendNotApproved`.
- 보내는 동안에만 `netguard.allow_hosts(api.anthropic.com:443)` (그 스레드만, 그 호스트 IP·포트만). DOCX·PDF 작업 프로세스는 `strict` 라 열 수 없다.
- 응답 검증: id·label·confidence 값·길이·중복을 코드로 다시 확인. 추출 값은 근거 문장에 글자 그대로 있어야 하고 위치는 우리 문장 위치만 쓴다.
  실패·거절·형식 오류는 규칙 결과(RuleJudge·RuleExtractor)로 대체. 시간 흐름·장면 시각 항목은 항상 규칙 추출.
- 보내는 글에 파일 이름·경로를 넣지 않는다 ('문서 1' 처럼 번호). 로그에는 요청 수·결과 종류·시간·토큰 수만.
- `AnalysisSession(local_only=False)` 에 `candidates()`(분석 전 후보 쌍 — 판정 계획용)·`reextract()`(확인 뒤 Claude 로 다시 뽑기) 추가. 리포트 `mode: "byok"`.
- 세션 DB 는 단계마다 다른 작업 스레드가 차례로 쓰므로 `check_same_thread=False` (동시에 쓰지 않음).

## 도메인 팩 스키마 (`domain.py`) — 고정 (2a·5단계에서 선택 키 추가)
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

5단계(소설)에서 추가한 선택 키 — 기존 팩은 그대로 동작:
```yaml
name_detection: true         # 등장인물 이름 자동 찾기 (characters.count_names, 세션 문서 전체에서 횟수 합산)
pronouns: [그, 그녀]          # 이름 후보에서 뺄 말
flashback_cues: [회상, 어린 시절, 년 전]   # 근거 문장·장 제목에 있으면 과거 장면
scene_time_patterns: ['(?P<time>\d{1,2}월\s?\d{1,2}일(?:\s?밤)?)']   # 장면 날짜, (?P<time>) 필수
attributes:
  - id: time_jump
    value_type: duration
    timeline: true           # 비교하지 않음. 다른 쌍의 sequence 에 '흐른 시간'으로 들어간다 (duration 만)
  - id: age
    value_type: number
    progression: increasing  # 읽는 순서대로 늘어나야 정상 (숫자 항목만)
  - id: status
    terminal_value: 사망     # 이 값 뒤에 다른 값이 나오면 모순 (회상 제외)
    patterns: ['(?P<subject>{NAME})(?:은|는|이|가)\s…(?P<value>죽었다|…)']   # {NAME} = 등장인물 이름 목록
  - id: location
    qualifier: scene_time    # 측정 대상 = 장면 날짜 (장이 바뀌면 초기화, 날짜 모르면 버림). scene_time_patterns 필요
```

소설 규칙 v3 에서 추가 (선택, 기존 팩 영향 없음):
```yaml
scene_time_patterns:         # 선택 그룹: day·part·clock → '날짜 + 시각(없으면 때)'. '5월 2일 밤 22:00' = '5월 2일 22:00'
  - '(?P<time>(?P<day>\d{1,2}월\s?\d{1,2}일)(?:\s?(?P<part>밤))?(?:\s?(?P<clock>\d{1,2}:\d{2}))?)'
  - '^\s?(?P<time>(?P<same_day>같은 날)…(?P<same_clock>같은 시각)?)'   # same_day·same_clock = 앞 장면을 이어 받음
scene_place_patterns:        # 장면 머리말 장소, (?P<place>) 필수. 날짜로 시작하는 문장의 '날짜 뒤 나머지'에 맞춘다
  - '^\s?,\s?(?P<place>…)\s?[.]?$'   # "5월 2일 22:00, 서쪽 방파제." → 그 장면에 이름이 나오는 인물마다 위치 사실
```
- 앞 장면이 문서 안에 없으면 추출기는 표시(`(같은 날) 23:00`, `(같은 시각)`)만 남기고, 세션이 `normalize.resolve_scene_times` 로 앞 문서의 마지막 장면 시각으로 푼다 (못 풀면 버림). 앞 문서의 '마지막 장면'은 그 문서에서 장면 시각이 붙은 사실 중 마지막 것이다.
소설 규칙 v4 에서 추가 (선택):
```yaml
reference_doc_patterns:      # 설정(기준) 문서의 줄 모양. 맞는 줄이 2줄 이상이면 설정 문서 (pipeline.looks_like_reference)
  - '^\s*(?:인물|등장인물|이름)\s?:'
  - '^\s*기준\s?시점\s?:'
```
- 설정 문서는 `documents.reference = 1` 로 저장하고, 읽는 순서(`FactStore.reading_order`, 사실 정렬, 후보 쌍의 sequence)에서 올린 순서와 상관없이 원고보다 앞에 둔다. `add_*(..., reference=True/False)` 로 직접 정할 수도 있다 (None = 자동).
- 설정 문서는 장면 시각 이어 받기(`_last_scene`)에 참여하지 않는다. 리포트 `documents[]` 에 `reference` 가 들어간다.
- 시간 흐름(timeline) 사실은 같은 문서에서 2문단 안에 같은 값이 다시 나오면 앞의 것만 쓴다 ("3년 후" + "3년이 흘렀다" = 3년).

소설 규칙 v5 에서 추가 (선택, 항목 키):
```yaml
attributes:
  - id: season
    fixed_subject: (배경)     # 대상이 인물이 아닌 항목: 모든 값을 이 대상으로 모은다 (신뢰도 0.85). 패턴의 subject·문장 속 인물보다 우선
    qualifier: chapter        # 측정 대상 = 장 ('2. STORY 02' — 장 번호 + 제목). 같은 장끼리만 비교. 장 제목이 없으면 None(문서 전체)
    time_varies: true         # 두 값 사이에 시간 흐름(timeline) 사실이 있거나 회상이면 change (0.7× / 0.5×)
    change_cues: [이듬해]     # 이 항목만의 변화 표현. 있으면 팩의 change_cues 대신 쓴다 ([] = 없음, 생략 = 팩의 것)
```
- 소설 팩 v5 는 이것으로 개수(count)·털 색(fur_color)·계절(season)·직함 이름(role_name)을 더하고, 장 제목 `STORY 01` 을 section_patterns 에 넣었다.
- number/quantity 정규화가 셈 단위 대·그루·채·척·마리·권·자루·필도 읽는다 ("세 그루" → `3`).

- scene_place_patterns 는 qualifier: scene_time 인 항목이 있어야 하고, 장면 장소 사실은 그 첫 항목으로 들어간다 (신뢰도 0.7, 근거 = 머리말 문장). 장소에 인물 이름이 있거나 대명사로 시작하면 버린다.
- `{NAME}`: `characters.apply_characters(pack, {"민수": ["김민수"]})` 가 이름 정규식으로 바꾼 새 팩을 만든다 (subject_patterns·aliases 도 보강). 이름이 없으면 `(?!)`(아무것도 못 찾음).

## 규칙 엔진 (`rules/`)
- **RuleExtractor**: 문장마다 팩 정규식 적용. 대상은 ① 패턴의 subject → ② 같은 문장 언급(값 앞 1.0 / 값 뒤 0.9) → ③ 범위 안 직전 언급 0.85 (범위가 chapter 면 장·항목 제목 속 대상 포함) → ④ 같은 문단 뒤쪽 언급 0.7 → ⑤ default_subject 0.5 순서로 정하고 그 값을 신뢰도로 쓴다.
  - timeline 항목은 대상 `(시간 흐름)`, scene_time 항목은 장면 날짜를 측정 대상으로 쓴다.
  - (소설 v3) 범위가 paragraph 일 때 목록 줄(`- 눈 색: 갈색`)은 앞 문단의 대상을 이어 받는다 (설정 문서 "인물: 하람" 아래). 한 항목 안에서 값 자리가 겹치면 앞 패턴의 값만 쓴다 ("항만 경찰" ↔ "경찰").
- **RuleJudge**: 같은 문장 → unknown(0.3×) / 기간 ±10% → consistent / (대상이 default_subject 이면 모순 이유에 '이름을 찾지 못한 값끼리 비교' 덧붙임, 신뢰도는 추출 0.5 그대로 → 낮음) / **terminal_value**: 끝 값 뒤 다른 값 → contradiction(0.9×, 쌍을 '끝 값 ↔ 그 뒤 등장'으로 바꿔 보고), 모두 회상이면 change, 뒤에 없으면 consistent / **progression**: 흐른 시간과 정확히 맞음 → change(0.8×), ±1년 → contradiction(0.45×, 확인 필요), 줄어듦 → contradiction(0.95×), 시간 흐름 표시 없이 늘어남 → contradiction(0.665×), 회상 → change(0.5×) / (change_allowed 또는 time_varies) + 회상 → change(0.5×) / time_varies + 사이에 시간 흐름 → change(0.7×) / change_cues(항목 것이 있으면 그것) → change(0.6×) / 그 외 contradiction (숫자 0.95×, 글 0.85×, 어림 표현 ×0.7, change_allowed ×0.6).
- **candidate_pairs(timeline_attributes, progression_attributes)**: timeline 항목은 비교 묶음에서 빼고 각 쌍의 `sequence` 에 끼운다. progression 항목은 값이 같아도 사이에 시간이 흐른 등장끼리 짝을 만든다 (3년 뒤에도 같은 나이).

## 정규화 값 형식 (`normalize.py`)
duration `P90D`(개월=30·년=365·주=7일) · percent `30%` · number/quantity `5` (고유어 두 자리 수: 스물다섯 살 → `25`) · money `12000000원` · date `2023-03(-05)` · text 동의어 적용 후 소문자. 해석 실패 시 `None`(원문 값으로 비교). 측정 대상(qualifier)은 `normalize_qualifier`: 소문자 + 끝 '율/률' 제거(3글자 이상) — '오류율' = '오류'. 평가 채점도 같은 함수를 쓴다. 대상 이름은 공백·대소문자 무시하고 세션에서 처음 나온 표기로 통일.

## 리포트 JSON (`report.py`, schema 1)
`{schema, app_version, mode, notice, pack{id,name,version,notices}, documents[], summary{documents,facts,subjects,candidates,contradictions,changes,unknown,consistent,contradictions_by_band}, findings[{id,key,label,confidence,band,subject,attribute,attribute_label,qualifier,cross_document,reason,judge,a,b}]}`
`a`/`b` = `{fact_id,value,normalized,evidence,doc_id,where,location{…,value_start,value_end},also_at[]}`. 정렬: 모순(신뢰도 높은 순) → 보류 → 변화. **원문 근거 문장 포함** → 내보내기 전 경고.

## 통계 파일 (`feedback.py`)
`{schema, app_version, date, total, false_positive_rate, rows[{pack, attribute, engine_label, band, cross_document, user_verdict, count}]}` — 대상·값·문장·파일명 없음.

## 입력 제한 (`config.Limits`)
파일 20MB · PDF 1000쪽 · DOCX 압축 해제 100MB/내부 파일 2000개 · 텍스트 200만 자 · 읽기 60초. Streamlit 업로드 20MB.

## 로그 (`log.py`)
앱 코드는 `logging`을 직접 쓰지 않고 `log_event(event, **fields)`만 쓴다. 필드는 숫자·불리언·짧은 영문 식별자만 허용. 이벤트: `read.done/error`, `split.done`, `ingest.done`, `analyze.done`, (7단계) `net.blocked`, `gui.analyze_done/analyze_error/export_done/export_error`, `qt.message`(Qt 내부 메시지는 종류만), (8단계) `byok.request/judge_done/extract_done/not_approved`, `net.allow_open/allow_close`, `key.saved/deleted/*_error`, `gui.byok_start/step/confirm/cancel/error`.
화면은 `setup_logging()` 을 부르지 않으므로 기본으로는 아무 로그도 출력·저장하지 않는다.

## 최종 화면 · 설치 파일 (7단계)
```
EditDocument.exe (= app/desktop.py)
  ├─ netguard.install_network_guard()          모든 모드에서 먼저
  ├─ --edit-document-parse-worker  → _parse_worker.main()   (PySide6 를 불러오지 않음)
  ├─ --self-check [--pack ID] FILE… → analysis.run_analysis → 개수만 JSON (설치 확인용)
  ├─ --byok-check                   → SDK·인증서·keyring 이 동작하는지 JSON (네트워크·키 없이, 8단계)
  └─ (없음) → qt_app.run_gui()
```
- 작업 프로세스 명령은 `reader.worker_command()`: 개발판 `[python, -m, edit_document._parse_worker]`, 설치 파일(`sys.frozen`) `[EditDocument.exe, --edit-document-parse-worker]`. 둘 다 `CREATE_NO_WINDOW`, 파이프 입출력, 제한 시간 지나면 종료.
- 설치 파일은 **onedir** 만 쓴다: onefile 은 실행마다 `%TEMP%` 에 풀어 '임시 파일 없음'에 어긋나고, 부모·자식 두 프로세스라 제한 시간 종료가 자식까지 닿지 않는다.
- 화면 흐름: `NewPage.start` → `MainWindow.start_analysis` → `AnalysisThread`(QThread) → `analysis.run_analysis` → `AnalysisOutput{report, facts, errors}` → `ReportPage`(요약 카드·`FindingCard`: 근거 두 개·[실제 모순]/[오탐]·추출 정보 보기, 내보내기) / `FactsPage`(대상별 항목표·타임라인). 설정 문서는 위치 앞 문서 이름에 ` (설정)` (`documents[].reference`).
- 문서 글자는 `QLabel` PlainText 또는 `html.escape` 한 글자로만 넣는다. 파일 대화상자는 Qt 대화상자(`DontUseNativeDialog`) + `no_dialog_history()` 로 최근 폴더 기록을 되돌린다.
- **BYOK 화면 (8단계)**: 분석 방식 라디오(무료 로컬 / Claude 판정만 / Claude 추출까지) + API 키 입력·바꾸기·지우기(keyring).
  `MainWindow._start_byok` → `analysis.ByokRun` 단계를 `StepThread` 로: `prepare`(읽기·규칙 추출, 보낼 것 모으기) → [ConfirmSendDialog] →
  `send_extraction`(추출까지) → [ConfirmSendDialog] → `finish`(판정) → `AnalysisOutput.byok`(요청·토큰·비용·오류 종류) → 리포트 상단 요약, 카드에 'Claude 판정'.
  '보내지 않기'면 세션을 닫고 아무것도 보내지 않는다. 대화상자·클라이언트는 `MainWindow.ask_api_key/confirm_send/byok_client_factory` (테스트에서 바꿔 끼움).

## 평가 (`evaluation/`, `eval/`)
gold.yaml(사람이 표시한 사실)에서 같은 키가 2번 이상 나오는 값 하나를 바꿔 모순을 심는다 → 탐지율/정밀도/오탐. gold 없으면 auto 모드(추출 결과에서 선택, 과대평가 주의). 오탐 = 삽입도 `known_inconsistencies`도 아닌 '모순' 판정.
