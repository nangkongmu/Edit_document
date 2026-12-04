"""3단계 정리: 값 표기 통합과 대상 이름 통합 (2b).

정규화 값 형식 (Fact.normalized) — 같은 뜻이면 같은 문자열이 되도록:
    duration  "P90D"            일 단위 (개월=30일, 년=365일, 주=7일). 석 달 = 3개월 = P90D
    percent   "30%"             12.5퍼센트 → "12.5%"
    number    "5"               다섯 명 / 5인 / 5명 → "5"
    quantity  "5"
    money     "12000000원"      1,200만 원 / 1천2백만원 → "12000000원"
    date      "2023-03" / "2023-03-05"
    text      동의어 적용 후 공백 정리·소문자 (리더 → 팀장)
해석하지 못하면 None (그때는 원문 값끼리 비교한다).
"""

from __future__ import annotations

import re
from dataclasses import replace

from .domain import AttributeSpec, DomainPack
from .models import Fact

DAYS = {"개월": 30, "달": 30, "년": 365, "해": 365, "주": 7, "일": 1}

NATIVE_NUMBERS = {
    "한": 1, "하나": 1, "일": 1, "두": 2, "둘": 2, "이": 2, "세": 3, "셋": 3, "석": 3, "삼": 3,
    "네": 4, "넷": 4, "넉": 4, "사": 4, "다섯": 5, "오": 5, "여섯": 6, "육": 6, "일곱": 7, "칠": 7,
    "여덟": 8, "팔": 8, "아홉": 9, "구": 9, "열": 10, "십": 10,
}
_NUM = r"\d+(?:\.\d+)?|" + "|".join(sorted(NATIVE_NUMBERS, key=len, reverse=True))
_DURATION = re.compile(rf"^(?P<num>{_NUM})\s?(?P<unit>개월|달|년|해|주|일)(?P<half>\s?반)?(?:간|동안)?$")
_PLAIN_NUMBER = re.compile(rf"^(?P<num>{_NUM})\s?(?:명|인|개|건|회|곳|번|배|살|세)?$")
# 두 자리 고유어 수: 스무 / 스물다섯 / 서른 / 열일곱 (나이)
NATIVE_TENS = {"열": 10, "스무": 20, "스물": 20, "서른": 30, "마흔": 40, "쉰": 50,
               "예순": 60, "일흔": 70, "여든": 80, "아흔": 90}
NATIVE_UNITS = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "석": 3, "네": 4, "넷": 4, "넉": 4,
                "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}
_NATIVE_COMPOUND = re.compile(
    "^(?P<tens>" + "|".join(sorted(NATIVE_TENS, key=len, reverse=True)) + r")\s?"
    "(?P<units>" + "|".join(sorted(NATIVE_UNITS, key=len, reverse=True)) + r")?"
    r"\s?(?P<rest>살|명|개|번)?$")
_PERCENT = re.compile(r"^(?P<num>\d+(?:\.\d+)?)\s?(?:%|퍼센트|프로)$")
_DATE = re.compile(r"^(?P<y>\d{4})\s?[.년/-]\s?(?P<m>\d{1,2})\s?(?:월)?(?:\s?[./-]?\s?(?P<d>\d{1,2})\s?일?)?\.?$")
_BIG_UNITS = (("조", 10**12), ("억", 10**8), ("만", 10**4))
_SMALL_UNITS = (("천", 1000), ("백", 100), ("십", 10))


# ---------------------------------------------------------------- 공개 함수

def normalize_value(value: str, attr: AttributeSpec, pack: DomainPack) -> str | None:
    v = apply_synonyms(" ".join(value.split()), attr, pack)
    try:
        if attr.value_type == "duration":
            days = duration_days_from_text(v)
            return None if days is None else f"P{_fmt(days)}D"
        if attr.value_type == "percent":
            m = _PERCENT.match(v)
            return None if not m else f"{_fmt(float(m.group('num')))}%"
        if attr.value_type in ("number", "quantity"):
            n = native_compound(v)
            if n is not None:
                return _fmt(n)
            m = _PLAIN_NUMBER.match(v.replace(",", ""))
            return None if not m else _fmt(_to_number(m.group("num")))
        if attr.value_type == "money":
            won = money_won(v)
            return None if won is None else f"{_fmt(won)}원"
        if attr.value_type == "date":
            m = _DATE.match(v)
            if not m:
                return None
            y, mo, d = int(m.group("y")), int(m.group("m")), m.group("d")
            if not 1 <= mo <= 12:
                return None
            return f"{y:04d}-{mo:02d}" + (f"-{int(d):02d}" if d else "")
        return v.casefold()                      # text
    except (ValueError, OverflowError):
        return None


def apply_synonyms(value: str, attr: AttributeSpec, pack: DomainPack) -> str:
    """값 전체가 사전에 있으면 바꾼다 (공백 차이 무시). 항목 사전이 전체 사전보다 우선."""
    key = value.replace(" ", "")
    for table in (attr.synonyms, pack.synonyms):
        for k, v in table.items():
            if k.replace(" ", "") == key:
                return v
    return value


def duration_days_from_text(v: str) -> float | None:
    m = _DURATION.match(v.strip())
    if not m:
        return None
    n = _to_number(m.group("num"))
    if m.group("half"):
        n += 0.5
    return n * DAYS[m.group("unit")]


def native_compound(v: str) -> int | None:
    """'스물다섯 살' → 25, '스무 살' → 20, '열일곱' → 17. 두 자리 고유어 수가 아니면 None."""
    m = _NATIVE_COMPOUND.match(v.strip())
    if not m:
        return None
    return NATIVE_TENS[m.group("tens")] + (NATIVE_UNITS[m.group("units")] if m.group("units") else 0)


def duration_days(normalized: str) -> float | None:
    """'P90D' → 90.0"""
    m = re.fullmatch(r"P(\d+(?:\.\d+)?)D", normalized or "")
    return float(m.group(1)) if m else None


def number_of(normalized: str) -> float | None:
    """'30%' / '5' / '12000000원' → 숫자"""
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)(?:%|원)?", normalized or "")
    return float(m.group(1)) if m else None


def money_won(v: str) -> float | None:
    """'1억 2천만 원' / '1,200만 원' / '1.5억' / '3000000원' → 원 단위 숫자."""
    s = v.replace(",", "").replace(" ", "").removesuffix("원")
    if not s:
        return None
    try:
        total, rest = 0.0, s
        for unit, mult in _BIG_UNITS:
            if unit in rest:
                head, rest = rest.split(unit, 1)
                total += _small_number(head, empty=1.0) * mult
        if rest:
            total += _small_number(rest, empty=0.0)
        return total
    except ValueError:
        return None


def _small_number(chunk: str, empty: float) -> float:
    """만 단위 아래: '1천2백' → 1200, '1200' → 1200, '' → empty"""
    if not chunk:
        return empty
    total, rest = 0.0, chunk
    for unit, mult in _SMALL_UNITS:
        if unit in rest:
            head, rest = rest.split(unit, 1)
            total += (float(head) if head else 1.0) * mult
    if rest:
        total += float(rest)            # 숫자가 아니면 ValueError
    return total


def normalize_qualifier(q: str | None) -> str | None:
    """측정 대상 표기 통합: 소문자 + 끝의 '율/률' 떼기 ('오류율' = '오류', '이탈률' = '이탈'). 두 글자 이하는 그대로."""
    if not q:
        return None
    q = q.strip().casefold()
    if len(q) > 2 and q[-1] in "율률":
        q = q[:-1]
    return q or None


def subject_key(name: str) -> str:
    """대상 비교 키: 공백·대소문자 차이 무시."""
    return re.sub(r"\s+", "", name).casefold()


class Normalizer:
    """세션 하나 동안 쓰는 정리기. 대상 이름은 처음 나온 표기로 통일한다."""

    def __init__(self, pack: DomainPack) -> None:
        self.pack = pack
        self._display: dict[str, str] = {}

    def subject(self, name: str) -> str:
        name = self.pack.canonical_subject(" ".join(name.split()))
        return self._display.setdefault(subject_key(name), name)

    def apply(self, f: Fact) -> Fact:
        attr = self.pack.attribute(f.attribute)
        return replace(
            f,
            subject=self.subject(f.subject),
            qualifier=normalize_qualifier(f.qualifier),
            normalized=normalize_value(f.value, attr, self.pack),
        )


# ---------------------------------------------------------------- 내부

def _to_number(s: str) -> float:
    if s in NATIVE_NUMBERS:
        return float(NATIVE_NUMBERS[s])
    return float(s)


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"
