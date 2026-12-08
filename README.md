# 문서 일관성 검사기 (Edit_document)

자소서·이력서·소설에서 **앞뒤가 맞지 않는 내용**을 찾아 주는 Windows용 로컬 프로그램입니다.
문서에서 사실(대상 · 항목 · 값 · 위치)을 뽑아 비교하고, 서로 충돌하는 곳을 **근거 문장 두 개와 위치, 신뢰도**와 함께 보여 줍니다.

> 예: 이력서에는 "프로젝트 기간 3개월", 자소서에는 "넉 달" · 1화에서 갈색 눈이던 인물이 3화에서 푸른 눈

**문서는 이 PC에서 처리됩니다.** 기본 모드는 무료이며 네트워크 요청을 하지 않습니다.

## 무엇을 찾나요

| 문서 종류 | 비교하는 항목 | 상태 |
|---|---|---|
| 자소서·이력서 | 프로젝트 기간, 성과 수치(%), 팀 규모, 역할 | 사용 가능 |
| 소설·시나리오·웹소설 | 눈 색, 머리색, 나이, 직업, 같은 시각의 위치, 사망 뒤 등장, 같은 이야기 안의 개수·털 색·계절·직함 이름 | 사용 가능 |
| 보고서·계약서 | 금액, 날짜, 수치 | 예정 |

- 같은 뜻의 다른 표기는 같은 값으로 봅니다: "석 달" = "3개월", "다섯 명" = "5인", "스물다섯 살" = "25세", "리더" = "팀장".
- **모순과 정상적인 변화를 구분합니다**: 계획 연장, 염색, 이직, 이동, "3년 후"처럼 시간이 흐른 뒤의 나이, 회상 장면.
- 결과는 **모순 / 변화로 판단 / 보류**로 나누고, 모순의 신뢰도를 높음 · 중간 · 낮음(확인 필요)으로 표시합니다.
- 지원 형식: **TXT, DOCX, PDF** (HWP는 PDF나 DOCX로 변환해 주세요).

## 설치

Python 3.12, Windows 기준입니다.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pip install -e .
```

## 사용법

### 화면

설치 파일: `EditDocument-<버전>-win64.zip` 을 풀고 `EditDocument.exe` 를 실행합니다 (인터넷 연결 필요 없음).
소스에서 실행하려면:

```powershell
.venv\Scripts\python app\desktop.py
```

설치 파일 만들기: `powershell -ExecutionPolicy Bypass -File installer\build.ps1` → `dist\` (Inno Setup 이 있으면 setup.exe 도).

개발용 Streamlit 시험판(`.venv\Scripts\streamlit run app\streamlit_app.py`, http://127.0.0.1:8501)도 그대로 있습니다.

문서 유형을 고르고 파일을 올리거나, **"샘플 문서로 체험하기"**로 불일치를 심어 둔 가상 문서를 바로 검사해 볼 수 있습니다.
소설은 등장인물 이름(별칭은 쉼표로)을 적으면 더 정확합니다. 적지 않으면 자동으로 찾습니다.

### 명령줄

```powershell
.venv\Scripts\python -m edit_document analyze 이력서.pdf 자소서.docx
.venv\Scripts\python -m edit_document analyze --pack novel 1화.txt 2화.txt --json report.json
```

`--json`으로 저장한 리포트에는 원문 근거 문장이 들어 있습니다. 공유할 때 주의하세요.

## 개인정보 보호 원칙

1. 무료 로컬 모드는 네트워크 요청을 하지 않습니다.
2. 원문과 결과는 저장하지 않고 분석 세션 메모리에만 둡니다.
3. 로그에는 본문, 파일명·경로, API 키를 남기지 않습니다 (오류 종류·개수·시간만).
4. 파일 형식·크기·페이지 수·처리 시간을 제한합니다.

## 동작 방식

```
분할 → 사실 추출 → 정리·저장 → 후보 추리기 → 모순 판정 → 리포트
(Kiwi)  (도메인 팩 규칙)  (표기 통합, 메모리 DB)  (SQL)  (모순 vs 변화)  (근거 문장·신뢰도)
```

문서 종류별 규칙은 `src/edit_document/packs/*.yaml`(도메인 팩)에 있어, 코드를 고치지 않고 항목과 표현을 늘릴 수 있습니다.
자세한 구조는 [ARCHITECTURE.md](ARCHITECTURE.md)에 있습니다.

## 정확도

일부러 값을 바꿔 심은 모순을 얼마나 찾는지 잽니다. 규칙을 고치는 데 쓰지 않은 '보류' 묶음 결과입니다.

| 문서 종류 | 탐지율 | 정밀도 |
|---|---|---|
| 자소서·이력서 (현재 규칙, 보류 set6) | 0.53 | 0.35 |
| 소설 (규칙 v4, set4 보류) | 0.85 | 1.00 |

- 평가 문서는 대부분 이 프로젝트에서 직접 쓴 가상 문서라, 실제 문서에서는 결과가 다를 수 있습니다.
- 소설은 설정(세계관) 문서를 알아보고 원고보다 먼저 읽습니다. 이 순서 문제를 고치기 전(v3)에는 같은 묶음의 정밀도가 0.24였습니다.
- 자세한 결과와 원인은 [eval/RESULTS.md](eval/RESULTS.md)에 있습니다.

```powershell
.venv\Scripts\python eval\run_eval.py --domain novel --trials 20
.venv\Scripts\python eval\run_planted.py --set synthetic_v1
```

## 앞으로 할 일

- 다른 사람이 쓴 실제 문서(가명 처리)로 평가하기
- 설치 파일 서명·Inno Setup 설치 프로그램 확인, 다른 Windows PC에서 실행 확인
- (선택) 사용자 API 키로 Claude 판정, 보고서·계약서 도메인

진행 상황은 [PROGRESS.md](PROGRESS.md), 기획 요약은 [SPEC.md](SPEC.md), 보안 점검 결과는 [SECURITY.md](SECURITY.md)에 있습니다.

## 테스트

```powershell
.venv\Scripts\python -m pytest
```
