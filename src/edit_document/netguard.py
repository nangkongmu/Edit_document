"""네트워크 차단 장치 (7단계, 8단계에서 BYOK 허용 범위 추가).

엔진에는 네트워크 코드가 없지만(보안 테스트로 확인), 설치 파일에 함께 묶인 라이브러리까지 포함해
'실수로라도 바깥으로 나가지 않게' 파이썬 감사 훅(sys.addaudithook)으로 소켓 연결·주소 찾기를 막는다.

- 앱 시작(app/desktop.py)과 DOCX·PDF 작업 프로세스(_parse_worker.main)에서 한 번 설치한다.
- 감사 훅은 한 번 설치하면 뗄 수 없다. 테스트는 새 프로세스에서 확인한다.
- 파이썬 밖(C++ 라이브러리)의 직접 통신까지 막지는 못한다. Qt 는 QtNetwork 를 쓰지 않고, Kiwi 는 통신하지 않는다.

BYOK 허용 범위 (8단계) — `allow_hosts(hosts, ports)`:
- 사용자가 전송 확인 화면에서 '보내기'를 누른 뒤, Claude 엔진이 API 를 부르는 동안에만 연다 (with 블록).
- 연 스레드에서만 통한다. 다른 스레드는 그 동안에도 그대로 막힌다.
- 주소 찾기는 허용한 호스트 이름(정확히 같은 이름)과 포트만, 연결은 그 이름을 찾아 나온 IP·포트만 통한다.
  그 밖의 호스트·IP·포트, bind·sendto 는 범위 안에서도 막힌다.
- 작업 프로세스는 `install_network_guard(strict=True)` 로 설치해 허용 범위를 아예 열 수 없다.

허용한 호스트의 IP 는 훅 안에서 그 이름을 한 번 더 찾아 얻는다 (훅은 결과를 볼 수 없어서). 바로 뒤에 라이브러리가
같은 이름을 찾으므로 운영체제 DNS 캐시에서 같은 답이 나온다.
"""

from __future__ import annotations

import logging
import sys
import threading
from contextlib import contextmanager
from typing import Iterable, Iterator

from .log import log_event

BLOCKED_EVENTS = frozenset({
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg",
    "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo",
})


class NetworkBlocked(OSError):
    """허용하지 않은 네트워크 사용을 막았을 때."""


_state = {"installed": False, "attempts": 0, "strict": False, "allowed": 0}
_local = threading.local()          # 이 스레드에서 열린 허용 범위: hosts, ports, ips, resolving


def _scope():
    return getattr(_local, "scope", None)


def _norm_host(host: object) -> str | None:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return None
    return host.strip().rstrip(".").lower()


def _norm_port(port: object) -> int | None:
    if isinstance(port, bytes):
        port = port.decode("ascii", "replace")
    try:
        return int(port)                                   # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _allowed(event: str, args: tuple) -> bool:
    scope = _scope()
    if scope is None:
        return False
    if scope["resolving"]:                                 # 아래 _learn_ips 가 부른 주소 찾기
        return event == "socket.getaddrinfo"
    if event == "socket.getaddrinfo":
        host, port = _norm_host(args[0]), _norm_port(args[1])
        if host in scope["hosts"] and port in scope["ports"]:
            _learn_ips(scope, host, port)
            return True
        return False
    if event == "socket.connect":
        address = args[1] if len(args) > 1 else None
        if not isinstance(address, tuple) or len(address) < 2:
            return False
        host, port = _norm_host(address[0]), _norm_port(address[1])
        return port in scope["ports"] and (host in scope["ips"] or host in scope["hosts"])
    return False                                           # bind·sendto 등은 범위 안에서도 막는다


def _learn_ips(scope: dict, host: str, port: int) -> None:
    import socket

    scope["resolving"] = True
    try:
        for *_, sockaddr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
            scope["ips"].add(_norm_host(sockaddr[0]))
    except OSError:
        pass                                               # 못 찾으면 연결도 못 하므로 그대로 둔다
    finally:
        scope["resolving"] = False


def _hook(event: str, args: tuple) -> None:
    if event in BLOCKED_EVENTS:
        if _allowed(event, args):
            _state["allowed"] += 1
            return
        _state["attempts"] += 1
        log_event("net.blocked", level=logging.WARNING, kind=event)
        raise NetworkBlocked("허용하지 않은 네트워크 사용을 막았습니다.")


def install_network_guard(strict: bool = False) -> None:
    """이 프로세스에서 소켓 연결·주소 찾기를 막는다 (여러 번 불러도 한 번만 설치).
    strict=True 면 BYOK 허용 범위(allow_hosts)도 열 수 없다 (작업 프로세스)."""
    if strict:
        _state["strict"] = True
    if not _state["installed"]:
        sys.addaudithook(_hook)
        _state["installed"] = True


def is_installed() -> bool:
    return bool(_state["installed"])


@contextmanager
def allow_hosts(hosts: Iterable[str], ports: Iterable[int] = (443,)) -> Iterator[None]:
    """with 블록 동안, 이 스레드에서만 hosts:ports 로 가는 연결을 허용한다 (BYOK 전송 확인 뒤에만 쓴다)."""
    if _state["strict"]:
        raise NetworkBlocked("이 프로세스에서는 네트워크를 쓸 수 없습니다.")
    if _scope() is not None:
        raise RuntimeError("허용 범위를 겹쳐 열 수 없습니다.")
    scope = {"hosts": {h for h in map(_norm_host, hosts) if h}, "ports": {int(p) for p in ports},
             "ips": set(), "resolving": False}
    _local.scope = scope
    log_event("net.allow_open", hosts=len(scope["hosts"]))
    try:
        yield
    finally:
        _local.scope = None
        log_event("net.allow_close")


def blocked_attempts() -> int:
    """설치 뒤 막은 네트워크 시도 횟수."""
    return _state["attempts"]


def allowed_events() -> int:
    """허용 범위 안에서 통과시킨 주소 찾기·연결 횟수."""
    return _state["allowed"]
