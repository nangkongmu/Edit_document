"""화면에서 쓰는 분석 실행 (Qt 없음 — 작업 스레드와 설치 확인 모드가 함께 쓴다).

엔진 API(AnalysisSession·report)만 쓴다. 결과는 메모리에만 두고 파일로 저장하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from edit_document.characters import parse_character_lines
from edit_document.models import confidence_band
from edit_document.packs import builtin_pack
from edit_document.pipeline import AnalysisSession
from edit_document.reader import DocumentError
from edit_document.rules import RuleExtractor

BAND_TEXT = {"high": "높음", "medium": "중간", "low": "낮음(확인 필요)"}
REFERENCE_MARK = " (설정)"


@dataclass
class AnalysisOutput:
    report: dict[str, Any]
    facts: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)        # 화면에만 보여 준다 (로그에 넣지 않음)


def run_analysis(pack_id: str, files: Sequence[tuple[str, Path | bytes]], characters: str = "") -> AnalysisOutput:
    """files: (표시 이름, 경로 또는 바이트). 읽지 못한 파일은 errors 에 넣고 나머지로 분석한다."""
    pack = builtin_pack(pack_id)
    errors: list[str] = []
    with AnalysisSession(pack, RuleExtractor(), characters=parse_character_lines(characters)) as s:
        for shown, src in files:
            try:
                if isinstance(src, bytes):
                    s.add_bytes(src, shown)
                else:
                    s.add_file(src, label=Path(shown).stem)
            except DocumentError as e:
                errors.append(f"{shown}: {e}")
        result = s.analyze()
        refs = s.store.reference_ids()
        labels = {d: l + (REFERENCE_MARK if d in refs else "") for d, l, _ in s.store.documents()}
        seq = s.store.reading_order()          # 설정 문서가 먼저 (소설 v4)
        facts = [{
            "subject": f.subject,
            "attribute": f.attribute,
            "attribute_label": pack.attribute(f.attribute).label,
            "qualifier": f.qualifier or "",
            "value": f.value,
            "compare_value": f.compare_value,
            "where": f.location.describe(labels.get(f.location.doc_id)),
            "line": f.location.line,
            "seq": seq.get(f.location.doc_id, 0),
            "band": BAND_TEXT[confidence_band(f.confidence).value],
            "evidence": f.evidence,
        } for f in s.store.facts()]
    # 세션 DB(메모리)는 여기서 닫힌다. 화면에 필요한 결과만 남긴다.
    return AnalysisOutput(report=result.report, facts=facts, errors=errors)


# ---------------------------------------------------------------- 추출 정보 화면용 계산

STATUS_CONFLICT, STATUS_DIFFERENT, STATUS_OK = "⚠ 충돌", "△ 값 다름(변화·보류)", "✔ 일치"


def subject_view(facts: list[dict[str, Any]], report: dict[str, Any] | None, subject: str) -> dict[str, Any]:
    """대상 하나의 항목별 표·타임라인·개수."""
    rows = [f for f in facts if f["subject"] == subject]
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        groups.setdefault((r["attribute"], r["qualifier"]), []).append(r)
    flagged = {(f["attribute"], f["qualifier"] or "") for f in (report or {}).get("findings", [])
               if f["subject"] == subject and f["label"] == "contradiction"}

    def status(key: tuple[str, str]) -> str:
        if key in flagged:
            return STATUS_CONFLICT
        if len({r["compare_value"] for r in groups[key]}) > 1:
            return STATUS_DIFFERENT
        return STATUS_OK

    items = []
    for key, rs in sorted(groups.items()):
        values: list[str] = []
        for r in rs:
            if r["value"] not in values:
                values.append(r["value"])
        items.append({"status": status(key), "attribute_label": rs[0]["attribute_label"],
                      "qualifier": key[1], "values": " / ".join(values), "count": len(rs)})
    timeline = [{**r, "status": status((r["attribute"], r["qualifier"]))}
                for r in sorted(rows, key=lambda r: (r["seq"], r["line"]))]
    return {"facts": len(rows), "items": items, "timeline": timeline,
            "conflicts": sum(1 for k in groups if k in flagged)}
