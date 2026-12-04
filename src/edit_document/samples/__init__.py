"""체험용 샘플 문서 (가상 인물, 불일치를 일부러 심어 둠). API 없이 결과 화면을 체험하기 위한 것."""

from __future__ import annotations

from pathlib import Path

SAMPLES_DIR = Path(__file__).parent


def sample_files(pack_id: str) -> list[Path]:
    return sorted((SAMPLES_DIR / pack_id).glob("*.txt"))
