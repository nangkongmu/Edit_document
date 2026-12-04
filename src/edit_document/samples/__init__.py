"""체험용 샘플 문서 (가상 인물, 불일치를 일부러 심어 둠). API 없이 결과 화면을 체험하기 위한 것.

'_' 로 시작하는 파일은 문서가 아니다: _characters.txt = 소설 샘플의 등장인물 목록 (한 줄에 한 명, 쉼표로 별칭).
"""

from __future__ import annotations

from pathlib import Path

SAMPLES_DIR = Path(__file__).parent


def sample_files(pack_id: str) -> list[Path]:
    return sorted(p for p in (SAMPLES_DIR / pack_id).glob("*.txt") if not p.name.startswith("_"))


def sample_characters(pack_id: str) -> str:
    p = SAMPLES_DIR / pack_id / "_characters.txt"
    return p.read_text(encoding="utf-8") if p.exists() else ""
