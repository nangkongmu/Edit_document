"""API 키 보관 (8단계 BYOK) — keyring(Windows 자격 증명 관리자)에만 둔다.

- 파일·설정(QSettings)·환경 변수·로그·오류 메시지·리포트에 키를 쓰지 않는다.
- 오류 메시지는 고정 문장이고, 키 글자를 되풀이하지 않는다.
- 화면은 키를 들고 있지 않는다: 보낼 때 load_api_key() 로 꺼내 클라이언트에 넘기고, 분석이 끝나면 클라이언트를 닫는다.
"""

from __future__ import annotations

import logging
import re

from .log import log_event

SERVICE = "EditDocument"
USERNAME = "anthropic_api_key"
# Anthropic API 키 모양: sk-ant- 로 시작, 영문·숫자·-·_ (길이는 넉넉히)
_KEY_SHAPE = re.compile(r"^sk-ant-[A-Za-z0-9_\-]{8,400}$")


class KeyStoreError(RuntimeError):
    """키를 저장·읽기·지우기 못했을 때 (메시지에 키를 넣지 않는다)."""


def _keyring():
    import keyring

    return keyring


def backend_name() -> str:
    return type(_keyring().get_keyring()).__name__


def looks_like_api_key(key: str) -> bool:
    return bool(_KEY_SHAPE.match(key.strip()))


def save_api_key(key: str) -> None:
    key = key.strip()
    if not looks_like_api_key(key):
        raise KeyStoreError("API 키 모양이 아닙니다. 'sk-ant-' 로 시작하는 키를 붙여 넣어 주세요.")
    try:
        _keyring().set_password(SERVICE, USERNAME, key)
    except Exception as e:
        log_event("key.save_error", level=logging.WARNING, kind=type(e).__name__)
        raise KeyStoreError("API 키를 Windows 자격 증명 관리자에 저장하지 못했습니다.") from None
    log_event("key.saved")


def load_api_key() -> str | None:
    try:
        key = _keyring().get_password(SERVICE, USERNAME)
    except Exception as e:
        log_event("key.load_error", level=logging.WARNING, kind=type(e).__name__)
        raise KeyStoreError("Windows 자격 증명 관리자에서 API 키를 읽지 못했습니다.") from None
    return key or None


def has_api_key() -> bool:
    try:
        return load_api_key() is not None
    except KeyStoreError:
        return False


def delete_api_key() -> bool:
    """키를 지운다. 지운 키가 있었으면 True."""
    kr = _keyring()
    try:
        if kr.get_password(SERVICE, USERNAME) is None:
            return False
        kr.delete_password(SERVICE, USERNAME)
    except Exception as e:
        log_event("key.delete_error", level=logging.WARNING, kind=type(e).__name__)
        raise KeyStoreError("API 키를 지우지 못했습니다.") from None
    log_event("key.deleted")
    return True
