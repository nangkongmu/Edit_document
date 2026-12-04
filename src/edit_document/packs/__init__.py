"""도메인 팩 로더. 앱에 동봉된 팩은 이 폴더의 *.yaml 이다."""

from __future__ import annotations

from pathlib import Path

import yaml

from ..domain import DomainPack, DomainPackError

PACKS_DIR = Path(__file__).parent
MAX_PACK_BYTES = 256 * 1024


def load_pack(path: str | Path) -> DomainPack:
    """YAML 파일 → DomainPack. safe_load 만 쓴다 (YAML 안의 파이썬 객체 생성 금지)."""
    p = Path(path)
    if p.stat().st_size > MAX_PACK_BYTES:
        raise DomainPackError("도메인 팩 파일이 너무 큽니다.")
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise DomainPackError(f"도메인 팩 YAML 문법 오류: {e}") from e
    return DomainPack.from_dict(data)


def builtin_pack_ids() -> list[str]:
    return sorted(p.stem for p in PACKS_DIR.glob("*.yaml"))


def builtin_pack(pack_id: str) -> DomainPack:
    if pack_id not in builtin_pack_ids():
        raise KeyError(pack_id)
    return load_pack(PACKS_DIR / f"{pack_id}.yaml")
