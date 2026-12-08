"""규칙 기반 판정기 (무료 로컬 모드의 5번 단계).

판정 순서:
  1. 두 값이 같은 문장에 함께 있음          → 보류(unknown)  "3개월 중 2개월은…" 같은 문장일 가능성
  2. 단위만 다르고 사실상 같은 값 (±10%)    → 같은 내용(consistent)  예: 12주 ↔ 3개월
  3. 끝 값 항목(terminal_value, 예: 사망)  → 끝 값 뒤에 다른 값이 나오면 모순, 회상이면 변화
  4. 늘어나는 항목(progression, 예: 나이)   → 사이에 흐른 시간과 맞으면 변화, 줄었거나 안 맞으면 모순
  5. 바뀔 수 있는 항목 + 회상 표현          → 변화 (과거 장면)  (v5: time_varies 항목도)
  5'. 시간에 따라 달라지는 항목(time_varies) + 두 값 사이에 시간 흐름 → 변화  예: 1월 → '아홉 달 뒤' 단풍
  6. 근거 문장에 변화 표현(change_cues)     → 정상적인 변화(change)  예: 3개월 계획 → 4개월로 연장
     (v5: 항목에 change_cues 가 있으면 팩의 것 대신 그것만 쓴다)
  7. 그 밖                                   → 모순(contradiction)

회상 표현 = 팩의 flashback_cues 가 근거 문장이나 장 제목에 있음.
대상이 팩의 기본 대상(default_subject, 예: '지원자')이면 모순 이유에 "이름을 찾지 못한 값끼리 비교"를 덧붙인다.
(v5 에서 보류로 돌렸다가, 남이 쓴 예시 세트에서 진짜 모순을 가려 되돌림 — eval/RESULTS.md 3장)

신뢰도 = 두 사실의 추출 신뢰도 중 낮은 값 × 항목 계수
  · 숫자 항목 0.95, 글 항목 0.85
  · 어림 표현(약·여·정도…)이 붙어 있으면 × 0.7
  · 바뀔 수 있는 항목(change_allowed)이면 × 0.6
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Sequence

from ..domain import AttributeSpec, DomainPack
from ..engines import Judge
from ..models import CandidatePair, Fact, Verdict, VerdictLabel
from ..normalize import duration_days, normalize_value, number_of

NUMERIC_TYPES = frozenset({"number", "percent", "duration", "money", "quantity"})
DURATION_TOLERANCE = 0.10
AGE_TOLERANCE_YEARS = 1          # 생일 전후 차이 — 이만큼 어긋나면 '낮음(확인 필요)' 모순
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

        # 3. 끝 값 (사망 뒤 등장)
        if attr.terminal_value:
            return self._terminal(p, attr, pack, base)

        # 4. 늘어나는 값 (나이)
        if attr.progression == "increasing":
            return self._progression(p, pack, base)

        # 5. 바뀔 수 있는 항목의 회상 장면
        if (attr.change_allowed or attr.time_varies) and (_flashback(a, pack) or _flashback(b, pack)):
            return verdict(VerdictLabel.CHANGE, 0.5 * base,
                           "회상(과거) 장면에 나온 값일 수 있습니다.")

        # 5'. 사이에 시간이 흐름 (계절·개수)
        if attr.time_varies:
            elapsed = _elapsed_years(p, pack)
            if elapsed > 0:
                return verdict(VerdictLabel.CHANGE, 0.7 * base,
                               f"두 장면 사이에 시간이 흘러(약 {_elapsed_text(elapsed)}) 달라졌을 수 있습니다.")

        # 6. 변화 표현
        cues = attr.change_cues if attr.change_cues is not None else pack.change_cues
        cue = next((c for c in cues if c in a.evidence or c in b.evidence), None)
        if cue:
            return verdict(VerdictLabel.CHANGE, 0.6 * base,
                           f"근거 문장에 '{cue}' 표현이 있어 정상적인 변화(계획 변경·염색·이동 등)일 수 있습니다.")

        # 7. 모순
        conf = base * (0.95 if attr.value_type in NUMERIC_TYPES else 0.85)
        notes: list[str] = []
        if _has_approx(a) or _has_approx(b):
            conf *= 0.7
            notes.append("어림 표현(약·여·정도 등)이 있어 확인이 필요합니다.")
        if pack.default_subject and a.subject == pack.default_subject:
            # 대상 이름을 못 찾은 값끼리 (신뢰도는 추출 단계에서 이미 0.5 → '낮음(확인 필요)')
            notes.append("프로젝트·활동 이름을 찾지 못한 값끼리 비교했습니다. "
                         "서로 다른 경험이면 문제없고, 같은 경험이면 확인이 필요합니다.")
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


    # ------------------------------------------------------------ 순서가 중요한 항목

    def _terminal(self, p: CandidatePair, attr: AttributeSpec, pack: DomainPack, base: float) -> Verdict:
        end = normalize_value(attr.terminal_value or "", attr, pack)
        seq = [f for f in p.sequence if f.attribute == attr.id] or [p.a, *p.a_others, p.b, *p.b_others]
        first = next((i for i, f in enumerate(seq) if f.compare_value == end), None)
        if first is None:                                    # 끝 값이 없는 쌍 (끝 값이 아닌 두 값)
            return Verdict(pair=p, label=VerdictLabel.CONSISTENT, confidence=round(0.5 * base, 3),
                           reason="끝 값이 없는 두 표현입니다.", judge=self.name)
        term = seq[first]
        later = [f for f in seq[first + 1:] if f.compare_value != end]
        if not later:
            return Verdict(pair=p, label=VerdictLabel.CONSISTENT, confidence=round(0.9 * base, 3),
                           reason=f"{josa(attr.label, '이', '가')} 마지막에 '{term.value}'(으)로 바뀌는 정상적인 흐름입니다.",
                           judge=self.name)
        live = [f for f in later if not _flashback(f, pack)]
        if not live:
            return Verdict(pair=replace(p, a=term, b=later[0], a_others=(), b_others=tuple(later[1:])),
                           label=VerdictLabel.CHANGE, confidence=round(0.5 * min(term.confidence, later[0].confidence), 3),
                           reason="'{}' 뒤에 다시 나오지만 회상(과거) 장면일 수 있습니다.".format(term.value),
                           judge=self.name)
        off = live[0]
        conf = 0.9 * min(term.confidence, off.confidence)
        return Verdict(
            pair=replace(p, a=term, b=off, a_others=(), b_others=tuple(live[1:])),
            label=VerdictLabel.CONTRADICTION, confidence=round(max(0.0, min(1.0, conf)), 3),
            reason=f"{term.subject}: '{term.value}' 뒤에 다시 등장합니다 ('{off.value}'). 회상 표현은 없습니다.",
            judge=self.name)

    def _progression(self, p: CandidatePair, pack: DomainPack, base: float) -> Verdict:
        a, b = p.a, p.b
        na, nb = number_of(a.normalized or ""), number_of(b.normalized or "")

        def verdict(label: VerdictLabel, conf: float, reason: str) -> Verdict:
            return Verdict(pair=p, label=label, confidence=round(max(0.0, min(1.0, conf)), 3),
                           reason=reason, judge=self.name)

        if na is None or nb is None:
            return verdict(VerdictLabel.UNKNOWN, 0.3 * base, "값을 숫자로 읽지 못했습니다.")
        elapsed = _elapsed_years(p, pack)
        delta = nb - na
        if _flashback(a, pack) or _flashback(b, pack):
            return verdict(VerdictLabel.CHANGE, 0.5 * base,
                           f"회상(과거) 장면의 나이일 수 있습니다 ('{a.value}' → '{b.value}').")
        if elapsed > 0 and abs(delta - elapsed) < 0.5:
            return verdict(VerdictLabel.CHANGE, 0.8 * base,
                           f"그 사이 약 {elapsed:g}년이 흘러 '{a.value}' → '{b.value}'(으)로 바뀌었습니다.")
        if elapsed > 0 and abs(delta - elapsed) <= AGE_TOLERANCE_YEARS:
            return verdict(VerdictLabel.CONTRADICTION, 0.45 * base,
                           f"그 사이 약 {elapsed:g}년이 흘렀는데 '{a.value}' → '{b.value}'(차이 {delta:g})입니다. "
                           "생일 전후라면 맞을 수 있어 확인이 필요합니다.")
        if delta < 0:
            return verdict(VerdictLabel.CONTRADICTION, 0.95 * base,
                           f"나중 장면에서 오히려 줄었습니다: '{a.value}' → '{b.value}' (회상 표현 없음).")
        if elapsed == 0:
            return verdict(VerdictLabel.CONTRADICTION, 0.95 * 0.7 * base,
                           f"시간이 흐른 표시 없이 '{a.value}' → '{b.value}'(으)로 바뀌었습니다. "
                           "중간에 시간이 흘렀다면 정상일 수 있어 확인이 필요합니다.")
        return verdict(VerdictLabel.CONTRADICTION, 0.95 * base,
                       f"그 사이 약 {elapsed:g}년이 흘렀는데 '{a.value}' → '{b.value}'(차이 {delta:g})입니다.")


def _flashback(f: Fact, pack: DomainPack) -> bool:
    where = f.evidence + " " + (f.location.chapter_title or "")
    return any(c in where for c in pack.flashback_cues)


def _elapsed_years(p: CandidatePair, pack: DomainPack) -> float:
    """sequence 에서 a 와 b 사이에 있는 시간 흐름 사실의 합 (년)."""
    tl = set(pack.timeline_attributes)
    ids = [f.fact_id for f in p.sequence]
    if p.a.fact_id not in ids or p.b.fact_id not in ids:
        return 0.0
    i, j = sorted((ids.index(p.a.fact_id), ids.index(p.b.fact_id)))
    days = sum(duration_days(f.normalized or "") or 0.0 for f in p.sequence[i + 1:j] if f.attribute in tl)
    return round(days / 365, 1)


def _elapsed_text(years: float) -> str:
    return f"{years:g}년" if years >= 1 else f"{round(years * 12):g}개월"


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
