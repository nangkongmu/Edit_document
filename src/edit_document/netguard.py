"""로컬 모드 네트워크 차단 장치 (7단계).

엔진에는 네트워크 코드가 없지만(보안 테스트로 확인), 설치 파일에 함께 묶인 라이브러리까지 포함해
'실수로라도 바깥으로 나가지 않게' 파이썬 감사 훅(sys.addaudithook)으로 소켓 연결·주소 찾기를 막는다.

- 앱 시작(app/desktop.py)과 DOCX·PDF 작업 프로세스(_parse_worker.main)에서 한 번 설치한다.
- 감사 훅은 한 번 설치하면 뗄 수 없다. 테스트는 새 프로세스에서 확인한다.
- 파이썬 밖(C++ 라이브러리)의 직접 통신까지 막지는 못한다. Qt 는 QtNetwork 를 쓰지 않고, Kiwi 는 통신하지 않는다.
- BYOK(8단계)에서 외부 API 를 쓸 때는 그 단계에서 허용 범위를 정한다.

이 모듈은 socket 을 import 하지 않는다 (이벤트 이름만 본다).
"""

from __future__ import annotations

import logging
import sys

from .log import log_event

BLOCKED_EVENTS = frozenset({
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg",
    "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo",
})


class NetworkBlocked(OSError):
    """로컬 모드에서 네트워크를 쓰려 했을 때."""


_state = {"installed": False, "attempts": 0}


def _hook(event: str, args: tuple) -> None:
    if event in BLOCKED_EVENTS:
        _state["attempts"] += 1
        log_event("net.blocked", level=logging.WARNING, kind=event)
        raise NetworkBlocked("로컬 모드에서는 네트워크를 쓰지 않습니다.")


def install_network_guard() -> None:
    """이 프로세스에서 소켓 연결·주소 찾기를 막는다 (여러 번 불러도 한 번만 설치)."""
    if not _state["installed"]:
        sys.addaudithook(_hook)
        _state["installed"] = True


def blocked_attempts() -> int:
    """설치 뒤 막은 네트워크 시도 횟수."""
    return _state["attempts"]
