# 보안 점검표 (6단계, 2026-12-05)

기획서 7장 보안 원칙을 하나씩 확인한 결과다. "확인 방법"의 테스트는 `tests/test_security.py`(없으면 표시한 파일)에 있다.
현재 범위: 무료 로컬 모드 + Streamlit 시험판. 최종 화면(PySide6)·설치 파일(7단계)과 BYOK(8단계)는 그 단계에서 다시 점검한다.

| # | 원칙 | 상태 | 어떻게 지키나 | 확인 방법 |
|---|---|---|---|---|
| 1 | 로컬 모드는 네트워크 요청을 하지 않는다 | ✅ | 엔진 코드에 네트워크 모듈 import 없음. 네트워크 엔진은 `ensure_local` 이 거부 | `test_no_network_modules_in_engine`, `test_full_flow_makes_no_network_request_and_no_temp_files` (새 프로세스에서 소켓을 막고 Kiwi 적재·TXT/DOCX/PDF 읽기·자소서·소설 분석·리포트까지), 차단 장치 자체 확인 `test_network_guard_itself_works`, `test_pipeline.py::test_network_engine_refused_in_local_mode` |
| 1-1 | 모델·사전 동봉, 자동 다운로드 금지 | ✅ (개발판) | Kiwi 모델은 설치된 `kiwipiepy_model` 패키지에서 읽는다 | 위 네트워크 차단 테스트 (Kiwi 첫 적재 포함). 설치 파일 동봉은 7단계 |
| 2 | 원문·결과는 기본 저장하지 않는다 (세션 메모리) | ✅ | `FactStore` 는 `:memory:` 만 허용. 업로드는 메모리에서 읽고, DOCX·PDF 는 파이프로 작업 프로세스에 넘긴다 | `test_store.py::test_file_db_refused`, 위 테스트의 '임시 파일 없음' (TEMP 폴더가 비어 있어야 함) |
| 3 | 로그에 본문·파일명·경로·API 키 금지 | ✅ | 엔진은 `log_event()` 만 쓰고, 값은 숫자·불리언·짧은 영문 식별자만 받는다. 작업 프로세스의 stderr(해석기 경고)는 버린다 | `test_log_event_calls_take_no_content_variables` (코드 검사: 로그 인자에 label·path·text 같은 변수 금지, 길이만 허용), `test_no_direct_logging_or_print_in_engine`, `test_logs_have_no_body_or_filename_across_whole_flow` (표식을 넣은 본문·파일명으로 읽기·이름 찾기·다시 뽑기·읽기 오류까지), `test_pipeline.py::test_log_event_rejects_text` |
| 3-1 | 오류 메시지에 파일명·경로 금지 | ✅ | `DocumentError` 메시지는 고정 한국어 문장 | `test_error_messages_have_no_path` |
| 4 | 형식 제한 (TXT·DOCX·PDF 만) | ✅ | 확장자 + 파일 시그니처 확인. `.docm`·`.hwp` 등 거부 | `test_only_txt_docx_pdf`, `test_reader.py` |
| 4-1 | 크기·페이지·압축 해제·글자 수 제한 | ✅ | `config.Limits` (20MB, 1000쪽, 압축 해제 100MB·2000개, 200만 자). 화면 업로드 한도도 20MB | `test_reader.py`, `test_worker_reports_parser_errors_by_type`, `test_streamlit_config_is_local_only` |
| 4-2 | 처리 시간 제한 | ✅ **이번에 보강** | 이전에는 PDF 페이지·DOCX 문단 *사이*에서만 시간을 확인했다 → 페이지 하나가 해석기 안에서 오래 걸리면 멈출 수 없었다. 이제 DOCX·PDF 해석은 작업 프로세스(`edit_document._parse_worker`)에서 하고, 제한 시간(60초)이 지나면 프로세스를 끝낸다 | `test_read_timeout_stops_the_parser` |
| 4-3 | 매크로·첨부 실행 금지 | ✅ | 글자만 읽는다 (python-docx·pypdf 는 매크로·스크립트를 실행하지 않음). 매크로 형식(.docm) 거부 | `test_only_txt_docx_pdf` |
| 5 | 최근 파일 목록에 경로 저장 안 함 | ✅ (해당 기능 없음) | 최근 파일 기능이 없다. 7단계 화면에서 만들면 경로 없이 | — |
| 5-1 | 리포트 내보내기 전 경고 | ✅ | 화면: "원문 근거 문장이 포함됩니다. 확인했습니다." 를 체크해야 버튼이 켜진다. 명령줄: `--json` 도움말과 저장 후 안내 | `test_export_needs_confirmation` |
| 5-2 | 통계 파일에 내용 없음 | ✅ | 팩·항목·판정·신뢰도 구간·버전·날짜만 | `test_app.py::test_stats_file_has_no_content` |
| 6 | 화면은 이 PC 에서만 열린다 | ✅ (시험판) | Streamlit `127.0.0.1` 바인딩, 사용 통계 끔, 오류 상세(경로) 숨김, XSRF 보호 | `test_streamlit_config_is_local_only` |

## 이번 점검에서 바꾼 것
- **DOCX·PDF 해석을 작업 프로세스로 분리** (`reader._parse_isolated`, `_parse_worker.py`).
  - 처음엔 `multiprocessing(spawn)` 으로 만들었으나, Streamlit 처럼 실행 파일로 시작한 앱에서 자식 프로세스가 주 모듈을 다시 실행해 실패했다 (테스트로는 드러나지 않고 실제 Streamlit 화면에서 확인). → `python -m edit_document._parse_worker` 를 직접 띄우는 방식으로 바꿨고, Streamlit 안에서 DOCX·PDF 읽기를 다시 확인했다.
  - 주고받는 것: 표준 입력으로 JSON 머리(형식·제한값) + 파일 바이트, 표준 출력으로 JSON 결과. 임시 파일·로그 없음. Windows 에서는 콘솔 창을 띄우지 않는다.
  - 대가: DOCX·PDF 한 개마다 파이썬 프로세스를 하나 띄운다 (이 PC 에서 약 0.4초).
- 보안 테스트 17개 추가 (`tests/test_security.py`).

## 남은 위험 · 다음 단계에서 볼 것
- **7단계 (설치 파일)**: PyInstaller 등으로 묶으면 `sys.executable` 이 앱 실행 파일이 된다 → 작업 프로세스를 띄우는 방법을 그 단계에서 바꿔야 한다 (같은 실행 파일에 작업 모드 인자 추가 등). Kiwi 모델 동봉·자동 업데이트 없음도 설치 파일에서 다시 확인.
- **분석 단계 시간 제한 없음**: 읽기는 60초로 끊지만, 사실 추출(정규식)·판정에는 시간 상한이 없다. 글자 수 200만 자 상한이 있고, 내장 팩 정규식은 중첩 반복을 피했다. 사용자 팩 불러오기를 화면에 열 때 다시 볼 것.
- **Streamlit 시험판 자체 로그**: Streamlit 서버는 자체 로그를 콘솔에 낸다 (업로드 내용은 남기지 않음). 최종 화면은 PySide6 로 바뀌므로 그때 앱 전체 로그 경로를 다시 확인.
- **세션 메모리**: 분석 세션 동안 문서 분할 결과(본문)와 리포트가 메모리에 있다. 프로그램을 닫으면 사라지지만, 메모리 덤프·스왑까지 막지는 않는다.
- **BYOK (8단계)**: API 키 keyring 보관, 전송 전 확인 화면, 모델 응답 원문 로그 금지는 그 단계에서 점검.
