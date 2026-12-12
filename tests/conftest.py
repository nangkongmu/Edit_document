from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))   # tests/helpers.py 를 import 하기 위해

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def novel_path() -> Path:
    return FIXTURES / "novel_sample.txt"


@pytest.fixture(autouse=True)
def memory_keyring():
    """모든 테스트에서 keyring 을 메모리 백엔드로 바꾼다 (실제 Windows 자격 증명 관리자를 읽거나 쓰지 않음)."""
    import keyring

    before = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(before)


from keyring.backend import KeyringBackend  # noqa: E402  (helpers 는 keyring 을 불러오지 않는다 — 로컬 흐름 검사용)


class MemoryKeyring(KeyringBackend):
    """테스트용 keyring 백엔드 (메모리). 실제 Windows 자격 증명 관리자를 건드리지 않는다."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        del self.store[(service, username)]
