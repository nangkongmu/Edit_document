"""규칙 기반 판정기 (무료 로컬 모드의 5번 단계).

판정 순서:
  1. 두 값이 같은 문장에 함께 있음          → 보류(unknown)  "3개월 중 2개월은…" 같은 문장일 가능성
  2. 단위만 다르고 사실상 같은 값 (±10%)    → 같은 내용(consistent)  예: 12주 ↔ 3개월
  3. 근거 문장에 변화 표현(change_cues)     → 정상적인 변화(change)  예: 3개월 계획 → 4개월로 연장
  4. 그 밖                                   → 모순(contradiction)

신뢰도 = 두 사실의 추출 신뢰도 중 낮은 값 × 항목 계수
  · 숫자 항목 0.95, 글 항목 0.85
  · 어림 표현(약·여·정도…)이 붙어 있으면 × 0.7
  · 바뀔 수 있는 항목(change_allowed)이면 × 0.6
"""

from __future__ import annotations

import re
from typing import Sequence

from ..domain import DomainPack
from ..engines import Judge
from ..models import CandidatePair, Fact, Verdict, VerdictLabel
from ..normalize import duration_days, number_of

NUMERIC_TYPES = frozenset({"number", "percent", "duration", "money", "quantity"})
DURATION_TOLERANCE = 0.10
_APPROX_BEFORE = re.compile(r"(?:약|대략|거의|최소|최대|무려)\s?$")
_APPROX_AFTER = re.compile(r"^\s?(?:여|정도|가량|남짓|이상|이하|넘게|내외|안팎|쯤)")


class RuleJudge(Judge):
    name = "rules"

    def judge(self, pairs: Sequence[CandidatePair], pack: DomainPack) -> list[Verdict]:
        return [self._judge_one(p, pack) for p in pairs]

    def _judge_one(self, p: CandidatePair, pack: DomainPack) -> Verdict:
        a, b = p.a, p.b
        attr = pack.attribute(a.attribute)
        base = min(a.confidence, b.confidence)

        def verdict(label: VerdictLabel, conf: float, reason: str) -> Verdict:
            return Verdict(pair=p, label=label, confidence=round(max(0.0, min(1.0, conf)), 3),
                           reason=reason, judge=self.name)

        # 1. 같은 문장
        if a.location.doc_id == b.location.doc_id and a.location.start == b.location.start:
            return verdict(VerdictLabel.UNKNOWN, 0.3 * base,
                           "두 값이 같은 문장에 함께 있어 서로 다른 내용을 말하는 것일 수 있습니다.")

        # 2. 단위만 다른 같은 값
        if attr.value_type == "duration":
            da, db = duration_days(a.normalized or ""), duration_days(b.normalized or "")
            if da and db and abs(da - db) <= DURATION_TOLERANCE * max(da, db):
                return verdict(VerdictLabel.CONSISTENT, 0.9 * base,
                               f"표기는 다르지만 거의 같은 기간입니다 (약 {da:.0f}일 / {db:.0f}일).")

        # 3. 변화 표현
        cue = next((c for c in pack.change_cues if c in a.evidence or c in b.evidence), None)
        if cue:
            return verdict(VerdictLabel.CHANGE, 0.6 * base,
                           f"근거 문장에 '{cue}' 표현이 있어 계획·변경에 따른 정상적인 변화일 수 있습니다.")

        # 4. 모순
        conf = base * (0.95 if attr.value_type in NUMERIC_TYPES else 0.85)
        notes: list[str] = []
        if _has_approx(a) or _has_approx(b):
            conf *= 0.7
            notes.append("어림 표현(약·여·정도 등)이 있어 확인이 필요합니다.")
        if attr.change_allowed:
            conf *= 0.6
            notes.append(f"{josa(attr.label, '은', '는')} 시간에 따라 바뀔 수 있는 항목입니다.")
        reason = f"{josa(attr.label, '이', '가')} 다르게 적혀 있습니다: '{a.value}' ↔ '{b.value}'"
        detail = _numeric_detail(attr.value_type, a, b)
        if detail:
            reason += f" ({detail})"
        reason += "."
        if notes:
            reason += " " + " ".join(notes)
        return verdict(VerdictLabel.CONTRADICTION, conf, reason)


def josa(word: str, with_final: str, without_final: str) -> str:
    """받침에 맞는 조사를 붙인다: josa('기간','이','가') → '기간이', josa('팀 규모','이','가') → '팀 규모가'"""
    last = word.rstrip()[-1:] if word.strip() else ""
    if "가" <= last <= "힣":
        has_final = (ord(last) - 0xAC00) % 28 != 0
    else:
        has_final = last.isdigit() and last in "013678"   # 영(0)·일·삼·육·칠·팔
    return word + (with_final if has_final else without_final)


def _has_approx(f: Fact) -> bool:
    if f.value_start is None or f.value_end is None:
        return False
    rel_s = f.value_start - f.location.start
    rel_e = f.value_end - f.location.start
    return bool(_APPROX_BEFORE.search(f.evidence[max(0, rel_s - 4):rel_s])
                or _APPROX_AFTER.match(f.evidence[rel_e:rel_e + 4]))


def _numeric_detail(value_type: str, a: Fact, b: Fact) -> str:
    if value_type == "duration":
        da, db = duration_days(a.normalized or ""), duration_days(b.normalized or "")
        if da and db:
            return f"약 {da:.0f}일 vs {db:.0f}일"
    if value_type in ("percent", "number", "quantity", "money"):
        na, nb = number_of(a.normalized or ""), number_of(b.normalized or "")
        if na is not None and nb is not None:
            diff = abs(na - nb)
            unit = "%p" if value_type == "percent" else ""
            return f"차이 {diff:g}{unit}"
    return ""
