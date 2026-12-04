"""평가 실행과 지표 계산 (개발·평가 전용 — pandas 는 앱에 넣지 않는다).

지표 (기획서 10장):
  재현율(탐지율) = 찾아낸 삽입 모순 / 삽입한 모순
  정밀도         = 맞게 찾은 것 / 모순이라고 알린 것 전체
  오탐 수        = 삽입하지 않은 곳을 모순이라고 알린 수
                   (기준 묶음에 원래 있던 불일치는 따로 'baseline_findings' 로 센다)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Sequence

from ..domain import DomainPack
from ..engines import Extractor, Judge
from ..pipeline import AnalysisSession
from ..normalize import normalize_qualifier, subject_key
from .inject import Gold, Injection, Trial

EngineFactory = Callable[[], tuple[Extractor, Judge | None]]


@dataclass
class TrialResult:
    trial: int
    attribute: str | None
    injected: bool
    detected: bool                       # 삽입한 모순을 '모순'으로 찾았나
    detected_as: str | None              # 찾았지만 change/unknown 으로 분류했으면 그 판정
    band: str | None
    false_positives: int
    candidates: int
    ms: int
    original: str | None = None
    new: str | None = None
    fp_details: list[str] = field(default_factory=list)


def _matches(finding: dict, inj: Injection) -> bool:
    if (subject_key(finding["subject"]), finding["attribute"], normalize_qualifier(finding["qualifier"]) or "") != (
            subject_key(inj.subject), inj.attribute, normalize_qualifier(inj.qualifier) or ""):
        return False
    values = {finding["a"]["normalized"] or finding["a"]["value"],
              finding["b"]["normalized"] or finding["b"]["value"]}
    return inj.new_norm in values


def _finding_key(f: dict) -> tuple:
    return (subject_key(f["subject"]), f["attribute"], normalize_qualifier(f["qualifier"]) or "",
            frozenset({f["a"]["value"], f["b"]["value"]}))


def _baseline_keys(report: dict) -> set[tuple]:
    return {_finding_key(f) for f in report["findings"] if f["label"] == "contradiction"}


def _known_keys(gold: Gold) -> set[tuple]:
    return {
        (subject_key(k["subject"]), k["attribute"], normalize_qualifier(k.get("qualifier")) or "",
         frozenset(str(v) for v in k["values"]))
        for k in gold.known_inconsistencies
    }


def run_trials(trials: Sequence[Trial], pack: DomainPack, engines: EngineFactory,
               gold: Gold | None = None) -> tuple[list[TrialResult], int]:
    """모든 묶음을 분석한다. 돌려주는 값: (삽입 묶음 결과 목록, 기준 묶음의 모순 수).

    오탐 판단:
      gold 있음 → 삽입한 것도, gold 의 known_inconsistencies 도 아닌 '모순' 판정은 모두 오탐.
                  (기준 묶음에서부터 잘못 잡는 것도 매 시도마다 사용자에게 보이므로 오탐으로 센다)
      gold 없음 → 기준 묶음에서 이미 나온 것은 '원래 불일치'로 보고 제외 (사람이 따로 확인).
    """
    results: list[TrialResult] = []
    excluded: set[tuple] = _known_keys(gold) if gold is not None else set()
    baseline_count = 0
    for trial in trials:
        extractor, judge = engines()
        t0 = time.monotonic()
        with AnalysisSession(pack, extractor, judge) as s:
            for text, label in zip(trial.texts, trial.labels):
                s.add_text(text, label)
            report = s.analyze().report
        ms = int((time.monotonic() - t0) * 1000)

        if trial.injection is None:
            baseline = _baseline_keys(report)
            baseline_count = len(baseline)
            if gold is None:
                excluded = baseline
            continue

        inj = trial.injection
        hit = [f for f in report["findings"] if _matches(f, inj)]
        contradiction_hit = next((f for f in hit if f["label"] == "contradiction"), None)
        other = [f for f in report["findings"]
                 if f["label"] == "contradiction" and not _matches(f, inj)
                 and _finding_key(f) not in excluded]
        results.append(TrialResult(
            trial=trial.trial,
            attribute=inj.attribute,
            injected=True,
            detected=contradiction_hit is not None,
            detected_as=None if contradiction_hit or not hit else hit[0]["label"],
            band=contradiction_hit["band"] if contradiction_hit else None,
            false_positives=len(other),
            candidates=report["summary"]["candidates"],
            ms=ms,
            original=inj.original,
            new=inj.new,
            fp_details=[f"{f['subject']}/{f['attribute']}/{f['qualifier']}: {f['a']['value']}↔{f['b']['value']}"
                        for f in other],
        ))
    return results, baseline_count


def summarize(results: Sequence[TrialResult], baseline_findings: int, engine: str, domain: str) -> dict:
    injected = len(results)
    tp = sum(r.detected for r in results)
    fp = sum(r.false_positives for r in results)
    return {
        "domain": domain,
        "engine": engine,
        "injected": injected,
        "detected": tp,
        "recall": round(tp / injected, 3) if injected else None,
        "precision": round(tp / (tp + fp), 3) if (tp + fp) else None,
        "false_positives": fp,
        "baseline_findings": baseline_findings,
        "missed_as_change": sum(r.detected_as == "change" for r in results),
        "missed_as_unknown": sum(r.detected_as == "unknown" for r in results),
        "avg_candidates": round(sum(r.candidates for r in results) / injected, 2) if injected else None,
        "avg_ms": round(sum(r.ms for r in results) / injected, 1) if injected else None,
        "cost_usd": 0.0,
    }


def to_frames(results: Sequence[TrialResult], summary: dict):
    """pandas DataFrame (trial 상세, 항목별, 요약). pandas 는 여기서만 import 한다."""
    import pandas as pd

    detail = pd.DataFrame([{
        "trial": r.trial, "attribute": r.attribute, "original": r.original, "new": r.new,
        "detected": r.detected, "detected_as": r.detected_as, "band": r.band,
        "false_positives": r.false_positives, "candidates": r.candidates, "ms": r.ms,
        "fp_details": " | ".join(r.fp_details),
    } for r in results])
    by_attr = (detail.groupby("attribute")
               .agg(injected=("trial", "count"), detected=("detected", "sum"),
                    false_positives=("false_positives", "sum"))
               .reset_index())
    by_attr["recall"] = (by_attr["detected"] / by_attr["injected"]).round(3)
    return detail, by_attr, pd.DataFrame([summary])
