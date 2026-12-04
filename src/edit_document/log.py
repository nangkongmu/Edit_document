"""로그 규칙 (기획서 7-2 '로그').

본문, 파일명·경로, API 키, 모델 응답 원문은 기록하지 않는다.
오류 종류·개수·처리 시간만 남긴다.

강제 방법: 앱 코드는 logging 을 직접 쓰지 않고 log_event() 만 쓴다.
log_event 는 '이벤트 이름 + 숫자/불리언/짧은 식별자' 만 받으므로
본문 문자열이 실수로 섞여 들어갈 통로가 없다.
"""

from __future__ import annotations

import logging
import re

LOGGER_NAME = "edit_document"
_logger = logging.getLogger(LOGGER_NAME)
_logger.addHandler(logging.NullHandler())   # setup_logging() 전에는 아무것도 출력하지 않음

# 짧은 식별자만 허용: 영문/숫자/._- 로만 된 32자 이하 (예: "pdf", "resume", "FileTooLarge")
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.\-]{1,32}$")


class UnsafeLogValue(ValueError):
    """로그에 넣으면 안 되는 값(본문으로 보이는 문자열 등)을 넘겼을 때."""


def _check(key: str, value: object) -> object:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str) and _SAFE_TOKEN.match(value):
        return value
    raise UnsafeLogValue(f"log field '{key}' must be a number, bool or short identifier")


def log_event(event: str, level: int = logging.INFO, **fields: object) -> None:
    """안전한 구조화 로그. 예: log_event("read.done", fmt="pdf", chars=1234, ms=52)"""
    _check("event", event)
    safe = {k: _check(k, v) for k, v in fields.items()}
    if _logger.isEnabledFor(level):
        body = " ".join(f"{k}={v}" for k, v in sorted(safe.items()))
        _logger.log(level, "%s %s", event, body)


def setup_logging(level: int = logging.INFO) -> None:
    """앱 시작 시 1회 호출. 콘솔(stderr)에만 출력하고 파일로는 남기지 않는다."""
    logger = logging.getLogger(LOGGER_NAME)
    if not any(isinstance(h, logging.StreamHandler) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(level)
    # 서드파티 라이브러리(pypdf 등)의 경고에 본문 조각이 섞일 수 있어 기본은 ERROR 이상만.
    for name in ("pypdf", "docx"):
        logging.getLogger(name).setLevel(logging.ERROR)
