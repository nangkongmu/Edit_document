"""규칙 기반 사실 추출기 (무료 로컬 모드의 2번 단계).

도메인 팩의 정규식만으로 동작한다 — 도메인마다 코드를 바꾸지 않는다.

대상(subject) 정하기 — 값 하나마다 아래 순서로 찾는다:
  1. 값 패턴 자체의 (?P<subject>) 그룹                       신뢰도 1.0
  2. 같은 문장 안의 대상 언급 (값 앞의 가장 가까운 것 우선)   1.0 / 0.9(값 뒤)
  3. 범위(subject_scope) 안에서 직전에 언급된 대상           0.85
     (범위가 chapter 이면 장·항목 제목 속 대상도 '직전 언급'으로 친다: "1) Pocket Tutor — …")
     (범위가 paragraph 이면 목록 줄 "- 눈 색: 갈색" 은 앞 문단의 대상을 이어 받는다: "인물: 하람" 아래)
  4. 같은 문단 뒤쪽에서 처음 언급되는 대상                   0.7
  5. default_subject                                         0.5   (없으면 버림)

소설 팩(5단계):
  - timeline 항목("3년 후")은 대상이 없다 → TIMELINE_SUBJECT 로 저장 (비교하지 않고 시간 흐름으로만 쓴다)
  - qualifier: scene_time 항목(장소)은 그 장면의 날짜를 측정 대상으로 쓴다.
    날짜(scene_time_patterns)가 나오면 그 장(chapter)이 끝날 때까지 이어 받고, 날짜를 모르면 버린다.
  - v3: '같은 날 23:00' · '같은 시각' 은 앞 장면의 날짜·시각을 이어 받는다. 문서 안에 앞 장면이 없으면
    표시('(같은 날) 23:00')만 남기고, 세션이 앞 문서의 마지막 장면으로 푼다 (normalize.resolve_scene_times).
  - v3: 장면 머리말 '5월 2일 22:00, 서쪽 방파제.' (날짜로 시작하는 문장 + scene_place_patterns)의 장소는
    그 장면에 이름이 나오는 인물마다 위치 사실이 된다 (근거 = 머리말 문장, 신뢰도 0.7).
  - v5: fixed_subject 항목(계절)은 모든 값을 그 대상('(배경)')으로 모은다 (신뢰도 0.85 — 단서 낱말로 짐작한 값).
  - v5: qualifier: chapter 항목은 장('2. STORY 02' — 장 번호 + 제목)을 측정 대상으로 쓴다 → 같은 장(이야기)끼리만 비교된다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..domain import AttributeSpec, DomainPack
from ..normalize import SCENE_SAME_DAY, SCENE_SAME_TIME, scene_day
from ..engines import Extractor
from ..models import Fact, Paragraph, Sentence, SplitDocument

CONF_IN_PATTERN = 1.0
CONF_SAME_SENTENCE = 1.0
CONF_SAME_SENTENCE_AFTER = 0.9
CONF_CARRIED = 0.85
CONF_LATER_IN_PARAGRAPH = 0.7
CONF_DEFAULT = 0.5
CONF_SCENE_PLACE = 0.7          # 장면 머리말의 장소 → 그 장면에 나오는 인물의 위치
CONF_FIXED_SUBJECT = 0.85       # v5: 대상이 정해진 항목 (계절 단서 → 이야기 배경)
TIMELINE_SUBJECT = "(시간 흐름)"

_PARTICLE = re.compile(r"(?:으로부터|에서는|에서|에게|보다|까지|부터|으로|로|을|를|이|가|은|는|의|와|과|에|만)$")
# '도'는 조사(비용도)일 수도, 명사의 일부(만족도·속도)일 수도 있다. 아래로 끝나는 말은 '도'를 떼지 않는다.
_DO_NOUNS = (
    "만족도", "정확도", "속도", "인지도", "완성도", "참여도", "신뢰도", "선호도", "충성도", "몰입도",
    "빈도", "강도", "밀도", "온도", "정밀도", "난이도", "활용도", "의존도", "집중도", "기여도",
    "이해도", "숙련도", "재방문도", "편의도", "적합도", "유사도", "관심도",
)
# 목록 줄 ("- 나이: 34세"). 소설 설정 문서에서 "인물: 하람" 아래 줄들은 같은 인물로 본다.
_BULLET = re.compile(r"^\s*[-•·*▪◦]\s")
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
        place_rx = [re.compile(p) for p in pack.scene_place_patterns]
        place_attr = next((a for a in pack.attributes if a.qualifier == "scene_time"), None)
        pronouns = set(pack.pronouns)
        text = doc.document.text

        facts: list[Fact] = []
        current: str | None = None
        prev_scope: object = object()
        scene_time: str | None = None
        scene_place: tuple[str, int, int, Sentence, str] | None = None   # 값, 시작, 끝, 머리말 문장, 장면 시각
        placed: set[str] = set()
        prev_chapter: object = object()

        for para in doc.paragraphs:
            mentions = [self._mentions(s.text, subject_rx) for s in para.sentences]
            if para.chapter != prev_chapter:
                scene_time = None
                scene_place = None
                prev_chapter = para.chapter
            bullet = bool(para.sentences) and _BULLET.match(para.sentences[0].text) is not None
            for i, sent in enumerate(para.sentences):
                scope = _scope_key(pack.subject_scope, para, sent)
                if bullet and pack.subject_scope == "paragraph":
                    prev_scope = scope                                # 목록 줄은 앞 문단의 대상을 이어 받는다
                if scope != prev_scope:
                    current = None
                    prev_scope = scope
                    if pack.subject_scope == "chapter" and sent.location.chapter_title:
                        in_title = self._mentions(sent.location.chapter_title, subject_rx)
                        current = in_title[-1].name if in_title else None
                in_sentence = mentions[i]
                found = _scene_time(sent.text, time_rx, scene_time)
                if found is not None:
                    scene_time, tm = found
                    scene_place, placed = None, set()                 # 새 장면
                    if place_attr is not None and not sent.text[:tm.start()].strip():
                        scene_place = self._scene_place(sent, tm.end(), place_rx, subject_rx, pronouns, scene_time)
                if scene_place is not None and place_attr is not None:
                    for x in in_sentence:
                        if x.name in placed:
                            continue
                        placed.add(x.name)
                        value, ps, pe, header, when = scene_place
                        facts.append(Fact(
                            subject=x.name, attribute=place_attr.id, value=value,
                            location=header.location, evidence=header.text, confidence=CONF_SCENE_PLACE,
                            extractor=self.name, qualifier=when, value_start=ps, value_end=pe,
                        ))
                later = next((m[0].name for m in mentions[i + 1:] if m), None)

                for attr, patterns in attrs:
                    taken: list[tuple[int, int]] = []       # 같은 항목에서 이미 쓴 값 자리 (겹치면 앞 패턴 우선)
                    for rx in patterns:
                        for m in rx.finditer(sent.text):
                            vs, ve = m.span("value")
                            if vs == ve or any(vs < e and s < ve for s, e in taken):
                                continue
                            taken.append((vs, ve))
                            if attr.timeline:
                                subject, conf = TIMELINE_SUBJECT, CONF_IN_PATTERN
                            elif attr.fixed_subject:
                                subject, conf = attr.fixed_subject, CONF_FIXED_SUBJECT
                            else:
                                subject, conf = self._subject(m, vs, in_sentence, current, later, pack)
                            if not subject:
                                continue
                            if attr.qualifier == "scene_time":
                                if scene_time is None:
                                    continue
                                qualifier = scene_time
                            elif attr.qualifier == "chapter":
                                # 같은 제목이 되풀이되는 장(표 머리 등)끼리 섞이지 않게 장 번호를 붙인다
                                title = sent.location.chapter_title
                                qualifier = f"{para.chapter}. {title}" if title else None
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

    def _scene_place(self, sent: Sentence, after: int, place_rx: list[re.Pattern[str]],
                     subject_rx: list[re.Pattern[str]], pronouns: set[str], when: str
                     ) -> tuple[str, int, int, Sentence, str] | None:
        """날짜로 시작하는 문장의 나머지에서 장소. 인물 이름·대명사가 들어 있으면 장소로 보지 않는다."""
        rest = sent.text[after:]
        for rx in place_rx:
            m = rx.match(rest)
            if not m or not m.group("place").strip():
                continue
            vs, ve = after + m.start("place"), after + m.end("place")
            raw = sent.text[vs:ve]
            vs += len(raw) - len(raw.lstrip())
            ve -= len(raw) - len(raw.rstrip())
            place = sent.text[vs:ve]
            first = strip_particles(place.split()[0])
            if first in pronouns or self._mentions(place, subject_rx):
                return None
            return place, sent.location.start + vs, sent.location.start + ve, sent, when
        return None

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


def _scene_time(sentence: str, patterns: list[re.Pattern[str]], prev: str | None
                ) -> tuple[str, re.Match[str]] | None:
    """문장에 나온 장면 시각과 그 일치. 공백 차이는 없앤다.

    패턴에 day·part·clock 그룹이 있으면 '날짜 + 시각(시각이 없으면 때)' 로 맞춘다:
    '5월 2일 밤 22:00' → '5월 2일 22:00', '3월 5일 밤' → '3월 5일 밤'.
    same_day('같은 날')·same_clock('같은 시각')은 prev(앞 장면)를 이어 받고, prev 가 없으면 표시만 남긴다.
    """
    for rx in patterns:
        m = rx.search(sentence)
        if not m or not m.group("time"):
            continue
        names = rx.groupindex

        def g(n: str) -> str | None:
            return " ".join(m.group(n).split()) if n in names and m.group(n) else None

        if not any(n in names for n in ("day", "part", "clock", "same_day", "same_clock")):
            return " ".join(m.group("time").split()), m
        day, part, clock = g("day"), g("part"), g("clock")
        if g("same_clock") and not clock and day is None:
            return (prev or SCENE_SAME_TIME), m
        if day is None:
            day = scene_day(prev) or SCENE_SAME_DAY
        extra = clock or part
        return (f"{day} {extra}" if extra else day), m
    return None


def _scope_key(scope: str, para: Paragraph, sent: Sentence) -> object:
    if scope == "sentence":
        return (para.index, sent.location.sentence)
    if scope == "paragraph":
        return para.index
    if scope == "chapter":
        return ("ch", para.chapter)
    return "doc"
