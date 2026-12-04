"""입력 제한값 (기획서 7-2 '문서 파싱').

악성·비정상 문서로부터 앱을 보호하기 위한 상한이다. 값은 한곳에서만 관리하고,
테스트에서는 Limits 를 새로 만들어 작은 값으로 바꿔 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass

ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".txt", ".docx", ".pdf"})


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = 20 * 1024 * 1024          # 파일 크기 20 MB
    max_pdf_pages: int = 1000                        # PDF 페이지 수
    max_docx_uncompressed_bytes: int = 100 * 1024 * 1024  # DOCX(zip) 압축 해제 총량 100 MB
    max_docx_entries: int = 2000                     # DOCX 내부 파일 수
    max_chars: int = 2_000_000                       # 추출 텍스트 길이 (약 200만 자)
    max_seconds: float = 60.0                        # 문서 하나 읽기 제한 시간


DEFAULT_LIMITS = Limits()
