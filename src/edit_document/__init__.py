"""문서 일관성 검사기 (Edit_document).

공통 엔진: 분할 → 추출 → 정리 → 후보 추리기 → 판정 → 리포트.
문서 종류마다 달라지는 부분은 도메인 팩(DomainPack)으로 분리한다.
"""

__version__ = "0.1.0"

LOCAL_MODE_NOTICE = "문서는 이 PC에서 처리됩니다"
