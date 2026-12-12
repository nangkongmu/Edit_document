"""문서 일관성 검사기 (Edit_document).

공통 엔진: 분할 → 추출 → 정리 → 후보 추리기 → 판정 → 리포트.
문서 종류마다 달라지는 부분은 도메인 팩(DomainPack)으로 분리한다.
"""

__version__ = "0.3.0"

LOCAL_MODE_NOTICE = "문서는 이 PC에서 처리됩니다"
# BYOK (8단계) — 전송 확인 화면 문구는 claude.JUDGE_NOTICE / EXTRACT_NOTICE (SPEC 그대로)
BYOK_REPORT_NOTICE = "사용자가 확인한 내용을 외부 API(Claude)로 보내 분석했습니다"
