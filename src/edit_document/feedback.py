"""[실제 모순] / [오탐] 피드백과 '내용 없는' 통계 파일 (기획서 7-1, 11장).

통계 파일에는 문서 내용이 들어가지 않는다:
  문서 유형(팩 id), 모순 유형(항목 id), 엔진 판정·신뢰도 구간, 문서 간 여부, 사용자 판정, 앱 버전, 날짜.
대상 이름·값·근거 문장·파일 이름은 넣지 않는다. 베타 때 사용자가 이 파일을 직접 내보내 제출한다.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Any

from . import __version__

USER_VERDICTS = ("real", "false_positive")
STATS_SCHEMA = 1


@dataclass(frozen=True)
class FeedbackEntry:
    pack: str
    attribute: str
    engine_label: str        # contradiction / change / unknown
    band: str
    cross_document: bool
    user_verdict: str        # real / false_positive


class FeedbackLog:
    """세션 동안 메모리에만 보관. 같은 항목을 다시 누르면 마지막 판정으로 바뀐다."""

    def __init__(self) -> None:
        self._entries: dict[str, FeedbackEntry] = {}

    def record(self, report: dict[str, Any], finding: dict[str, Any], user_verdict: str) -> None:
        if user_verdict not in USER_VERDICTS:
            raise ValueError(user_verdict)
        self._entries[finding["key"]] = FeedbackEntry(
            pack=report["pack"]["id"],
            attribute=finding["attribute"],
            engine_label=finding["label"],
            band=finding["band"],
            cross_document=bool(finding["cross_document"]),
            user_verdict=user_verdict,
        )

    def verdict_of(self, finding_key: str) -> str | None:
        e = self._entries.get(finding_key)
        return e.user_verdict if e else None

    def __len__(self) -> int:
        return len(self._entries)

    def export_stats(self, today: date | None = None) -> dict[str, Any]:
        entries = list(self._entries.values())
        counts = Counter((e.pack, e.attribute, e.engine_label, e.band, e.cross_document, e.user_verdict)
                         for e in entries)
        fp = sum(e.user_verdict == "false_positive" for e in entries)
        return {
            "schema": STATS_SCHEMA,
            "app_version": __version__,
            "date": (today or date.today()).isoformat(),
            "total": len(entries),
            "false_positive_rate": round(fp / len(entries), 3) if entries else None,
            "rows": [
                {"pack": p, "attribute": a, "engine_label": l, "band": b, "cross_document": c,
                 "user_verdict": u, "count": n}
                for (p, a, l, b, c, u), n in sorted(counts.items())
            ],
        }

    def export_stats_json(self, today: date | None = None) -> str:
        return json.dumps(self.export_stats(today), ensure_ascii=False, indent=2)
