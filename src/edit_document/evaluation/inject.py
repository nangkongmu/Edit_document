"""불일치 삽입: 깨끗한(서로 맞는) 문서 묶음에서 값 하나를 바꿔 정답이 알려진 모순을 만든다.

삽입 대상은 사람이 표시한 정답 파일(gold.yaml)에서 고른다 — 추출기가 찾은 값에서 고르면
'추출기가 이미 찾은 것만' 시험하게 되어 탐지율이 부풀려지기 때문이다.
(gold 가 없을 때만 추출 결과에서 고르는 auto 모드를 쓰며, 결과에 그 사실을 표시한다.)

대상 고르기: 같은 (대상, 항목, 측정 대상)이 2번 이상 나오는 사실 → 하나를 바꾸면 반드시 충돌이 생긴다.
바꾸는 방법 (값 종류별):
  duration  숫자를 ±1~2 (20% 이상 차이 나게) — 단위만 다른 '같은 기간'으로 판정되지 않도록
  percent   ±2·3·5·10 %p
  quantity  ±1~2
  text      말뭉치에 나온 같은 항목의 다른 값 (예: 팀장 ↔ 팀원)
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Sequence

from ..domain import DomainPack
from ..engines import Extractor
from ..models import Fact
from ..normalize import NATIVE_NUMBERS, native_compound, normalize_qualifier, normalize_value, subject_key
from ..pipeline import AnalysisSession
from ..reader import document_from_text


@dataclass(frozen=True)
class Injection:
    trial: int
    doc_index: int          # 몇 번째 문서를 바꿨는지
    subject: str
    attribute: str
    qualifier: str | None
    original: str           # 원래 값 (원문 표기)
    new: str                # 바꾼 값 (원문 표기)
    original_norm: str
    new_norm: str
    value_start: int        # 바꾼 문서에서 새 값의 위치
    value_end: int


@dataclass(frozen=True)
class GoldFact:
    doc: str
    subject: str
    attribute: str
    qualifier: str | None
    value: str
    nth: int = 1

    @property
    def key(self) -> tuple[str, str, str]:
        return (subject_key(self.subject), self.attribute, normalize_qualifier(self.qualifier) or "")


@dataclass(frozen=True)
class Gold:
    facts: tuple[GoldFact, ...]
    known_inconsistencies: tuple[dict, ...] = ()


def load_gold(path) -> Gold:
    import yaml
    from pathlib import Path

    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    facts = tuple(
        GoldFact(doc=str(f["doc"]), subject=str(f["subject"]), attribute=str(f["attribute"]),
                 qualifier=(str(f["qualifier"]) if f.get("qualifier") else None),
                 value=str(f["value"]), nth=int(f.get("nth", 1)))
        for f in data.get("facts", [])
    )
    return Gold(facts=facts, known_inconsistencies=tuple(data.get("known_inconsistencies") or ()))


def _nth_span(text: str, value: str, nth: int) -> tuple[int, int] | None:
    pos = -1
    for _ in range(nth):
        pos = text.find(value, pos + 1)
        if pos < 0:
            return None
    return pos, pos + len(value)


@dataclass(frozen=True)
class Trial:
    trial: int
    texts: tuple[str, ...]          # 문서 묶음 (하나가 바뀐 상태)
    labels: tuple[str, ...]
    injection: Injection | None     # None 이면 바꾸지 않은 기준 묶음


def collect_targets(texts: Sequence[str], labels: Sequence[str], pack: DomainPack,
                    extractor: Extractor) -> tuple[list[Fact], dict[str, list[str]]]:
    """바꿀 수 있는 사실 목록과, 항목별로 관찰된 값(글 항목 바꾸기용)을 돌려준다."""
    with AnalysisSession(pack, extractor) as s:
        for t, l in zip(texts, labels):
            s.add_text(t, l)
        facts = s.store.facts()
    counts: dict[tuple, int] = {}
    for f in facts:
        counts[f.key] = counts.get(f.key, 0) + 1
    observed: dict[str, list[str]] = {}
    for f in facts:
        vals = observed.setdefault(f.attribute, [])
        if f.value not in vals:
            vals.append(f.value)
    targets = [f for f in facts if counts[f.key] >= 2 and f.value_start is not None]
    return targets, observed


def mutate_value(value: str, value_type: str, rng: random.Random,
                 observed: Sequence[str] = ()) -> str | None:
    """값을 '분명히 다른' 값으로 바꾼다. 바꿀 수 없으면 None."""
    if value_type in ("number", "quantity"):
        nc = native_compound(value)                 # '스물두 살' → 22 → '23살'
        if nc is not None:
            unit = re.sub(r"^.*?(살|명|개|번)?$", r"\1", value)
            return f"{nc + rng.choice([d for d in (1, 2, -1, 3) if nc + d > 0])}{unit}"
    if value_type in ("duration", "percent", "quantity", "number"):
        m = re.match(r"^(?P<num>\d+(?:\.\d+)?|" + "|".join(sorted(NATIVE_NUMBERS, key=len, reverse=True))
                     + r")(?P<rest>.*)$", value)
        if not m:
            return None
        num_s, rest = m.group("num"), m.group("rest")
        n = float(NATIVE_NUMBERS.get(num_s, 0)) if num_s in NATIVE_NUMBERS else float(num_s)
        if num_s in NATIVE_NUMBERS:
            rest = _digit_unit(rest)          # '석 달' → '3개월' 꼴로 바꿀 수 있게 단위 정리
        if value_type == "percent":
            deltas = [d for d in (2, 3, 5, 10, -2, -3, -5) if 0 < n + d <= 100]
        elif value_type == "duration":
            deltas = [d for d in (1, 2, -1, -2) if n + d > 0 and abs(d) / max(n, n + d) >= 0.2]
            if not deltas:
                deltas = [max(1, round(n * 0.5))]
        else:
            deltas = [d for d in (1, 2, -1) if n + d > 0]
        new_n = n + rng.choice(deltas)
        return f"{_fmt(new_n)}{rest}"
    others = [v for v in observed if v != value]
    return rng.choice(others) if others else None


@dataclass(frozen=True)
class _Target:
    doc_index: int
    subject: str
    attribute: str
    qualifier: str | None
    value: str
    normalized: str | None
    start: int
    end: int


def _gold_targets(gold: Gold, labels: Sequence[str], norm_texts: Sequence[str],
                  pack: DomainPack) -> tuple[list[_Target], dict[str, list[str]]]:
    counts: dict[tuple, int] = {}
    for g in gold.facts:
        counts[g.key] = counts.get(g.key, 0) + 1
    targets: list[_Target] = []
    observed: dict[str, list[str]] = {}
    for g in gold.facts:
        if g.doc not in labels:
            raise ValueError(f"gold 의 문서 '{g.doc}' 가 코퍼스에 없습니다.")
        attr = pack.attribute(g.attribute)          # 없는 항목이면 KeyError
        d = list(labels).index(g.doc)
        span = _nth_span(norm_texts[d], g.value, g.nth)
        if span is None:
            raise ValueError(f"gold 값 '{g.value}'(#{g.nth})를 문서 '{g.doc}'에서 찾지 못했습니다.")
        vals = observed.setdefault(g.attribute, [])
        if g.value not in vals:
            vals.append(g.value)
        if counts[g.key] >= 2:
            targets.append(_Target(d, g.subject, g.attribute, g.qualifier, g.value,
                                   normalize_value(g.value, attr, pack), *span))
    return targets, observed


def make_trials(texts: Sequence[str], labels: Sequence[str], pack: DomainPack, extractor: Extractor,
                n_trials: int, seed: int = 42, gold: Gold | None = None) -> list[Trial]:
    """기준 묶음 1개(trial 0) + 값 하나씩 바꾼 묶음 n_trials 개."""
    rng = random.Random(seed)
    doc_ids = [f"D{i + 1}" for i in range(len(texts))]
    norm_texts = [document_from_text(t, "x").text for t in texts]   # 위치는 정규화된 텍스트 기준
    if gold is not None:
        targets, observed = _gold_targets(gold, labels, norm_texts, pack)
    else:
        facts, observed = collect_targets(texts, labels, pack, extractor)
        targets = [_Target(doc_ids.index(f.location.doc_id), f.subject, f.attribute, f.qualifier,
                           f.value, f.normalized, f.value_start, f.value_end) for f in facts]
    if not targets:
        raise ValueError("바꿀 수 있는 사실이 없습니다 (같은 항목이 두 번 이상 나오는 문서가 필요합니다).")

    trials = [Trial(0, tuple(norm_texts), tuple(labels), None)]
    order = targets[:]
    rng.shuffle(order)
    i = 0
    attempts = 0
    while len(trials) <= n_trials and attempts < n_trials * 20:
        attempts += 1
        f = order[i % len(order)]
        i += 1
        attr = pack.attribute(f.attribute)
        # 글 항목: 다른 정답 값 + 팩 동의어 사전의 표기 (예: 금발 → 빨간). 정규화 값이 같으면 아래에서 거른다.
        pool = (*observed.get(f.attribute, ()), *(k for k in attr.synonyms if k not in observed.get(f.attribute, ())))
        new = mutate_value(f.value, attr.value_type, rng, pool)
        if new is None:
            continue
        new_norm = normalize_value(new, attr, pack)
        if new_norm is None or new_norm == f.normalized:
            continue
        d = f.doc_index
        t = norm_texts[d]
        mutated = t[:f.start] + new + t[f.end:]
        inj = Injection(
            trial=len(trials), doc_index=d, subject=f.subject, attribute=f.attribute,
            qualifier=f.qualifier, original=f.value, new=new,
            original_norm=f.normalized or f.value, new_norm=new_norm,
            value_start=f.start, value_end=f.start + len(new),
        )
        texts_i = list(norm_texts)
        texts_i[d] = mutated
        trials.append(Trial(inj.trial, tuple(texts_i), tuple(labels), inj))
    return trials


def _digit_unit(rest: str) -> str:
    r = rest.strip()
    return {"달": "개월", "해": "년"}.get(r, rest)


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"

