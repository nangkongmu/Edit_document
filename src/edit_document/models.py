"""공통 데이터 모델.

엔진의 모든 단계는 이 타입들로만 데이터를 주고받는다.

    Document ──split──▶ SplitDocument(Chapter / Paragraph / Sentence)
             ──extract──▶ Fact(대상, 항목, 값, 위치)
             ──candidates──▶ CandidatePair ──judge──▶ Verdict
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterator


# ---------------------------------------------------------------- 문서

@dataclass(frozen=True)
class Document:
    """읽어 들인 문서 1개. 원문은 메모리에만 있고 디스크에 저장하지 않는다."""

    doc_id: str                 # 세션 안에서 고유한 짧은 ID (예: "D1")
    label: str                  # 화면 표시용 이름 (예: "자소서1"). 로그에는 쓰지 않는다.
    fmt: str                    # "txt" | "docx" | "pdf"
    text: str
    # PDF 전용: 각 페이지가 시작하는 text 내 글자 위치 (0부터). 다른 형식은 빈 튜플.
    page_starts: tuple[int, ...] = ()

    def page_of(self, offset: int) -> int | None:
        """글자 위치 → 1부터 시작하는 PDF 페이지 번호."""
        if not self.page_starts:
            return None
        return bisect.bisect_right(self.page_starts, offset)


# ---------------------------------------------------------------- 위치

@dataclass(frozen=True)
class Location:
    """근거 문장의 위치. 번호는 모두 1부터 시작한다 (사람이 읽는 번호)."""

    doc_id: str
    start: int                  # 문서 text 안의 글자 시작 위치 (0부터, 포함)
    end: int                    # 글자 끝 위치 (미포함)
    line: int                   # 줄 번호
    paragraph: int              # 문서 전체 기준 문단 번호
    sentence: int               # 문단 안의 문장 번호
    chapter: int | None = None  # 장/항목 번호 (제목 줄이 없으면 None)
    chapter_title: str | None = None
    page: int | None = None     # PDF 페이지

    def describe(self, doc_label: str | None = None) -> str:
        parts: list[str] = []
        if doc_label:
            parts.append(doc_label)
        if self.chapter_title:
            parts.append(self.chapter_title)
        elif self.chapter is not None:
            parts.append(f"{self.chapter}장")
        if self.page is not None:
            parts.append(f"{self.page}쪽")
        parts.append(f"{self.paragraph}문단")
        parts.append(f"{self.line}줄")
        return " · ".join(parts)


# ---------------------------------------------------------------- 분할 결과

@dataclass(frozen=True)
class Sentence:
    text: str
    location: Location


@dataclass(frozen=True)
class Paragraph:
    index: int                  # 문서 전체 기준 문단 번호 (1부터)
    line: int
    start: int
    end: int
    text: str
    chapter: int | None
    sentences: tuple[Sentence, ...]


@dataclass(frozen=True)
class Chapter:
    index: int                  # 1부터. 첫 제목 이전 본문은 index 0 (서두)
    title: str | None
    start: int
    end: int


@dataclass(frozen=True)
class SplitDocument:
    document: Document
    chapters: tuple[Chapter, ...]
    paragraphs: tuple[Paragraph, ...]

    def sentences(self) -> Iterator[Sentence]:
        for p in self.paragraphs:
            yield from p.sentences

    @property
    def sentence_count(self) -> int:
        return sum(len(p.sentences) for p in self.paragraphs)


# ---------------------------------------------------------------- 사실(Fact)

@dataclass(frozen=True)
class Fact:
    """추출된 사실 카드 1장: (대상, 항목, 값, 위치)."""

    subject: str                # 대상: 인물 "민수", 프로젝트 "프로젝트 A", 항목 "용역비"
    attribute: str              # 항목: 도메인 팩의 attribute id (예: "eye_color", "period")
    value: str                  # 원문에 적힌 값 그대로 (예: "석 달")
    location: Location
    evidence: str               # 근거 문장
    normalized: str | None = None   # 정규화 값 (예: "P90D"). 2b 단계에서 채운다.
    confidence: float = 1.0     # 추출 신뢰도 0~1
    extractor: str = ""         # 어떤 분석 엔진이 뽑았는지
    fact_id: int | None = None  # 저장소가 부여하는 ID
    # 같은 대상·항목 안에서 무엇을 잰 값인지 (예: 성과 수치의 "비용", "만족도"). 없으면 None.
    qualifier: str | None = None
    # 값이 원문 어디에 있는지 (document.text 기준 글자 위치). 모르면 None.
    value_start: int | None = None
    value_end: int | None = None

    @property
    def compare_value(self) -> str:
        """비교에 쓰는 값: 정규화 값이 있으면 그것, 없으면 원문 값."""
        return self.normalized if self.normalized is not None else self.value

    @property
    def key(self) -> tuple[str, str, str]:
        """비교 묶음 키: (대상, 항목, 측정 대상)."""
        return (self.subject, self.attribute, self.qualifier or "")


# ---------------------------------------------------------------- 후보·판정

@dataclass(frozen=True)
class CandidatePair:
    """같은 대상·같은 항목인데 값이 다른 사실 쌍 (4단계 결과).

    a, b 는 각 값의 첫 등장(대표). 같은 값의 다른 등장 위치는 a_others / b_others.
    sequence 는 이 쌍의 모든 등장(a·b·others)과 그 사이의 시간 흐름 사실(팩의 timeline 항목)을
    읽는 순서(문서 순서 → 글자 위치)대로 늘어놓은 것. 순서가 중요한 판정(사망 뒤 등장, 나이)에 쓴다.
    """

    a: Fact
    b: Fact
    a_others: tuple[Fact, ...] = ()
    b_others: tuple[Fact, ...] = ()
    sequence: tuple[Fact, ...] = ()

    @property
    def cross_document(self) -> bool:
        return self.a.location.doc_id != self.b.location.doc_id


class VerdictLabel(str, Enum):
    CONTRADICTION = "contradiction"   # 모순
    CHANGE = "change"                 # 정상적인 변화 (염색, 이직, 개정)
    CONSISTENT = "consistent"         # 같은 내용 (표기만 다름)
    UNKNOWN = "unknown"               # 판단 보류


class ConfidenceBand(str, Enum):
    HIGH = "high"      # 높음 — #B5473A
    MEDIUM = "medium"  # 중간 — #C98A2B
    LOW = "low"        # 낮음(확인 필요) — #8C7B6B


@dataclass(frozen=True)
class Verdict:
    pair: CandidatePair
    label: VerdictLabel
    confidence: float
    reason: str = ""
    judge: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def band(self) -> ConfidenceBand:
        return confidence_band(self.confidence)


def confidence_band(confidence: float) -> ConfidenceBand:
    if confidence >= 0.8:
        return ConfidenceBand.HIGH
    if confidence >= 0.5:
        return ConfidenceBand.MEDIUM
    return ConfidenceBand.LOW
