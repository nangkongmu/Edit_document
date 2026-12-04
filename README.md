# Edit_document — 문서 일관성 검사기

소설·자소서·보고서에서 **앞뒤가 맞지 않는 내용**(눈 색, 프로젝트 기간, 계약 금액 등)을 찾아
근거 문장과 위치를 함께 보여 주는 Windows용 로컬 프로그램입니다.
기본 모드는 무료이며, **문서는 이 PC에서 처리됩니다.**

> 현재 상태: Phase A(기반) 완료 — 문서 읽기·분할·사실 저장 엔진. 모순 탐지는 다음 단계(자소서 도메인)에서 추가됩니다.

## 개발 환경 준비
```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pip install -e .
```

## 실행
```powershell
.venv\Scripts\python -m edit_document
.venv\Scripts\python -m edit_document inspect 문서.pdf
```
`inspect`는 문서를 읽어 장·문단·문장 개수만 보여 줍니다 (본문은 출력하지 않음).

## 테스트
```powershell
.venv\Scripts\python -m pytest
```

## 문서
- [SPEC.md](SPEC.md) — 기획 요약
- [ARCHITECTURE.md](ARCHITECTURE.md) — 구조·인터페이스·데이터 모델
- [PROGRESS.md](PROGRESS.md) — 진행 상황과 다음 할 일

지원 형식: TXT, DOCX, PDF (HWP는 PDF나 DOCX로 변환해 사용)
