"""규칙 기반 사실 추출기 (무료 로컬 모드의 2번 단계).

도메인 팩의 정규식만으로 동작한다 — 도메인마다 코드를 바꾸지 않는다.

대상(subject) 정하기 — 값 하나마다 아래 순서로 찾는다:
  1. 값 패턴 자체의 (?P<subject>) 그룹                       신뢰도 1.0
  2. 같은 문장 안의 대상 언급 (값 앞의 가장 가까운 것 우선)   1.0 / 0.9(값 뒤)
  3. 범위(subject_scope) 안에서 직전에 언급된 대상           0.85
     (범위가 chapter 이면 장·항목 제목 속 대상도 '직전 언급'으로 친다: "1) Pocket Tutor — …")
  4. 같은 문단 뒤쪽에서 처음 언급되는 대상                   0.7
  5. default_subject                                         0.5   (없으면 버림)

소설 팩(5단계):
  - timeline 항목("3년 후")은 대상이 없다 → TIMELINE_SUBJECT 로 저장 (비교하지 않고 시간 흐름으로만 쓴다)
  - qualifier: scene_time 항목(장소)은 그 장면의 날짜를 측정 대상으로 쓴다.
    날짜(scene_time_patterns)가 나오면 그 장(chapter)이 끝날 때까지 이어 받고, 날짜를 모르면 버린다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..domain import AttributeSpec, DomainPack
from ..engines import Extractor
from ..models import Fact, Paragraph, Sentence, SplitDocument

CONF_IN_PATTERN = 1.0
CONF_SAME_SENTENCE = 1.0
CONF_SAME_SENTENCE_AFTER = 0.9
CONF_CARRIED = 0.85
CONF_LATER_IN_PARAGRAPH = 0.7
CONF_DEFAULT = 0.5
TIMELINE_SUBJECT = "(시간 흐름)"

_PARTICLE = re.compile(r"(?:으로부터|에서는|에서|에게|보다|까지|부터|으로|로|을|를|이|가|은|는|의|와|과|에|만)$")
# '도'는 조사(비용도)일 수도, 명사의 일부(만족도·속도)일 수도 있다. 아래로 끝나는 말은 '도'를 떼지 않는다.
_DO_NOUNS = (
    "만족도", "정확도", "속도", "인지도", "완성도", "참여도", "신뢰도", "선호도", "충성도", "몰입도",
    "빈도", "강도", "밀도", "온도", "정밀도", "난이도", "활용도", "의존도", "집중도", "기여도",
    "이해도", "숙련도", "재방문도", "편의도", "적합도", "유사도", "관심도",
)
_PUNCT = re.compile(r"^[\"'“”‘’(\[「『<]+|[\"'“”‘’)\]」』>,.:;!?]+$")
_WORD = re.compile(r"^[가-힣A-Za-z][가-힣A-Za-z0-9]*$")
QUALIFIER_STOPWORDS = frozenset({
    "약", "총", "무려", "최대", "최소", "평균", "대비", "전년", "전년도", "기존", "이전", "이후",
    "이상", "이하", "정도", "가량", "작년", "전월", "지난해", "및", "그", "이", "약간", "각각", "매달", "매월", "연간",
    "기준", "전", "후", "결과", "그결과", "덕분", "끝에", "대략", "거의", "있는", "있던", "또한",
})


@dataclass(frozen=True)
class _Mention:
    name: str
    start: int      # 문장 안 위치
    end: int


class RuleExtractor(Extractor):
    name = "rules"

    def extract(self, doc: SplitDocument, pack: DomainPack) -> list[Fact]:
        subject_rx = [re.compile(p) for p in pack.subject_patterns]
        attrs = [(a, a.compiled()) for a in pack.attributes]
        time_rx = [re.compile(p) for p in pack.scene_time_patterns]
        text = doc.document.text

        facts: list[Fact] = []
        current: str | None = None
        prev_scope: object = object()
        scene_time: str | None = None
        prev_chapter: object = object()

        for para in doc.paragraphs:
            mentions = [self._mentions(s.text, subject_rx) for s in para.sentences]
            if para.chapter != prev_chapter:
                scene_time = None
                prev_chapter = para.chapter
            for i, sent in enumerate(para.sentences):
                scope = _scope_key(pack.subject_scope, para, sent)
                if scope != prev_scope:
                    current = None
                    prev_scope = scope
                    if pack.subject_scope == "chapter" and sent.location.chapter_title:
                        in_title = self._mentions(sent.location.chapter_title, subject_rx)
                        current = in_title[-1].name if in_title else None
                scene_time = _scene_time(sent.text, time_rx) or scene_time
                in_sentence = mentions[i]
                later = next((m[0].name for m in mentions[i + 1:] if m), None)

                seen: set[tuple[str, int]] = set()
                for attr, patterns in attrs:
                    for rx in patterns:
                        for m in rx.finditer(sent.text):
                            vs, ve = m.span("value")
                            if (attr.id, vs) in seen or vs == ve:
                                continue
                            seen.add((attr.id, vs))
                            if attr.timeline:
                                subject, conf = TIMELINE_SUBJECT, CONF_IN_PATTERN
                            else:
                                subject, conf = self._subject(m, vs, in_sentence, current, later, pack)
                            if not subject:
                                continue
                            if attr.qualifier == "scene_time":
                                if scene_time is None:
                                    continue
                                qualifier = scene_time
                            else:
                                qualifier = self._qualifier(m, attr, sent.text, vs)
                            abs_s = sent.location.start + vs
                            abs_e = sent.location.start + ve
                            facts.append(Fact(
                                subject=subject,
                                attribute=attr.id,
                                value=text[abs_s:abs_e],
                                location=sent.location,
                                evidence=sent.text,
                                confidence=conf,
                                extractor=self.name,
                                qualifier=qualifier,
                                value_start=abs_s,
                                value_end=abs_e,
                            ))
                if in_sentence:
                    current = in_sentence[-1].name
        return facts

    # ------------------------------------------------------------ 대상

    @staticmethod
    def _mentions(text: str, patterns: list[re.Pattern[str]]) -> list[_Mention]:
        found: list[_Mention] = []
        for rx in patterns:
            for m in rx.finditer(text):
                name = " ".join(m.group("subject").split())
                if name:
                    found.append(_Mention(name, m.start(), m.end()))
        found.sort(key=lambda x: x.start)
        # 겹치는 언급은 앞의 것만
        result: list[_Mention] = []
        for x in found:
            if not result or x.start >= result[-1].end:
                result.append(x)
        return result

    @staticmethod
    def _subject(m: re.Match[str], value_start: int, in_sentence: list[_Mention],
                 current: str | None, later: str | None, pack: DomainPack) -> tuple[str, float]:
        if "subject" in m.re.groupindex and m.group("subject"):
            return " ".join(m.group("subject").split()), CONF_IN_PATTERN
        before = [x for x in in_sentence if x.end <= value_start]
        if before:
            return before[-1].name, CONF_SAME_SENTENCE
        if in_sentence:
            # "6개월간 'ShopMate' 서비스를 개발" 처럼 값이 대상보다 앞에 오는 경우
            return in_sentence[0].name, CONF_SAME_SENTENCE_AFTER
        if current:
            return current, CONF_CARRIED
        if later:
            return later, CONF_LATER_IN_PARAGRAPH
        return pack.default_subject, CONF_DEFAULT

    # ------------------------------------------------------------ 측정 대상

    @staticmethod
    def _qualifier(m: re.Match[str], attr: AttributeSpec, sentence: str, value_start: int) -> str | None:
        if "qualifier" in m.re.groupindex and m.group("qualifier"):
            return m.group("qualifier").strip()
        if attr.qualifier != "preceding_word":
            return None
        words = sentence[:value_start].split()
        for raw in reversed(words[-4:]):
            w = strip_particles(_PUNCT.sub("", raw))
            if not w or w in QUALIFIER_STOPWORDS or not _WORD.match(w):
                continue
            return w
        return None


def strip_particles(word: str) -> str:
    """끝에 붙은 조사를 뗀다: '만족도가' → '만족도', '비용도' → '비용', '시간을' → '시간'."""
    w = _PARTICLE.sub("", word) or word
    if w.endswith("도") and len(w) > 1 and not w.endswith(_DO_NOUNS):
        w = w[:-1]
    return w


def _scene_time(sentence: str, patterns: list[re.Pattern[str]]) -> str | None:
    """문장에 나온 장면 날짜 ('3월 5일 밤' → '3월 5일 밤'). 공백 차이는 없앤다."""
    for rx in patterns:
        m = rx.search(sentence)
        if m and m.group("time"):
            return " ".join(m.group("time").split())
    return None


def _scope_key(scope: str, para: Paragraph, sent: Sentence) -> object:
    if scope == "sentence":
        return (para.index, sent.location.sentence)
    if scope == "paragraph":
        return para.index
    if scope == "chapter":
        return ("ch", para.chapter)
    return "doc"
