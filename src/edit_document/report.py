"""6단계 리포트: 판정 결과 → JSON 으로 바꿀 수 있는 dict.

주의: 리포트에는 원문 근거 문장이 들어 있다. 파일로 내보낼 때는 화면에서
"원문 근거 문장이 포함됩니다" 경고를 먼저 띄운다 (SPEC 보안 원칙 5).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any, Sequence

from . import BYOK_REPORT_NOTICE, LOCAL_MODE_NOTICE, __version__
from .domain import DomainPack
from .models import Fact, Verdict, VerdictLabel
from .store import FactStore

REPORT_SCHEMA = 1
# 리포트에 싣는 판정 (consistent 는 개수만 센다)
SHOWN = (VerdictLabel.CONTRADICTION, VerdictLabel.CHANGE, VerdictLabel.UNKNOWN)
_ORDER = {VerdictLabel.CONTRADICTION: 0, VerdictLabel.UNKNOWN: 1, VerdictLabel.CHANGE: 2}


def finding_key(v: Verdict) -> str:
    """판정 묶음의 안정적인 ID (같은 문서를 다시 분석해도 같다). 내용이 드러나지 않는 해시."""
    a, b = v.pair.a, v.pair.b
    raw = "\x1f".join([a.subject, a.attribute, a.qualifier or "", *sorted([a.compare_value, b.compare_value])])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_report(
    verdicts: Sequence[Verdict],
    store: FactStore,
    pack: DomainPack,
    mode: str = "local",
) -> dict[str, Any]:
    labels = {doc_id: label for doc_id, label, _ in store.documents()}
    refs = store.reference_ids()
    shown = sorted(
        (v for v in verdicts if v.label in SHOWN),
        key=lambda v: (_ORDER[v.label], -v.confidence),
    )
    findings = []
    for i, v in enumerate(shown, 1):
        a, b = v.pair.a, v.pair.b
        attr = pack.attribute(a.attribute)
        findings.append({
            "id": f"F{i}",
            "key": finding_key(v),
            "label": v.label.value,
            "confidence": v.confidence,
            "band": v.band.value,
            "subject": a.subject,
            "attribute": a.attribute,
            "attribute_label": attr.label,
            "qualifier": a.qualifier,
            "cross_document": v.pair.cross_document,
            "reason": v.reason,
            "judge": v.judge,
            "a": _side(a, v.pair.a_others, labels),
            "b": _side(b, v.pair.b_others, labels),
        })

    count = Counter(v.label for v in verdicts)
    bands = Counter(v.band.value for v in verdicts if v.label == VerdictLabel.CONTRADICTION)
    return {
        "schema": REPORT_SCHEMA,
        "app_version": __version__,
        "mode": mode,
        "notice": LOCAL_MODE_NOTICE if mode == "local" else BYOK_REPORT_NOTICE,
        "pack": {"id": pack.id, "name": pack.name, "version": pack.version, "notices": list(pack.notices)},
        "documents": [{"doc_id": d, "label": l, "fmt": f, "reference": d in refs} for d, l, f in store.documents()],
        "summary": {
            "documents": len(labels),
            "facts": store.count(),
            "subjects": len(store.subjects()),
            "candidates": len(verdicts),
            "contradictions": count[VerdictLabel.CONTRADICTION],
            "changes": count[VerdictLabel.CHANGE],
            "unknown": count[VerdictLabel.UNKNOWN],
            "consistent": count[VerdictLabel.CONSISTENT],
            "contradictions_by_band": {k: bands.get(k, 0) for k in ("high", "medium", "low")},
        },
        "findings": findings,
    }


def to_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


def _side(f: Fact, others: Sequence[Fact], labels: dict[str, str]) -> dict[str, Any]:
    return {
        "fact_id": f.fact_id,
        "value": f.value,
        "normalized": f.normalized,
        "evidence": f.evidence,
        "doc_id": f.location.doc_id,
        "where": f.location.describe(labels.get(f.location.doc_id)),
        "location": {
            "line": f.location.line,
            "paragraph": f.location.paragraph,
            "sentence": f.location.sentence,
            "chapter": f.location.chapter,
            "chapter_title": f.location.chapter_title,
            "page": f.location.page,
            "start": f.location.start,
            "end": f.location.end,
            "value_start": f.value_start,
            "value_end": f.value_end,
        },
        "also_at": [o.location.describe(labels.get(o.location.doc_id)) for o in others],
    }
