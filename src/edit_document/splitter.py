"""1단계 분할: 문서 → 장(항목) / 문단 / 문장.

- 장: 제목 줄 패턴(예: "3장 귀환", "제12화", "# 지원 동기")으로 구분. 도메인 팩이 패턴을 추가할 수 있다.
- 문단: 비어 있지 않은 줄 1개 = 문단 1개 (DOCX 문단·웹소설 줄 단위와 맞춤).
- 문장: Kiwi split_into_sents (기본) 또는 정규식 분리기(가벼운 대체용).

모든 위치는 Document.text 기준 글자 위치로 기록해, 나중에 근거 문장을 원문에서 그대로 잘라 보여 줄 수 있다.
"""

from __future__ import annotations

import bisect
import re
import threading
from typing import Iterable, Protocol, Sequence

from .log import log_event
from .models import Chapter, Document, Location, Paragraph, Sentence, SplitDocument

# 기본 장 제목 패턴. 제목 줄은 짧아야 한다 (MAX_HEADING_CHARS).
DEFAULT_SECTION_PATTERNS: tuple[str, ...] = (
    r"(?:제\s*)?\d{1,4}\s*(?:장|화|부|편|막)(?:[\s.:)\]].*)?",   # 3장 / 제 12 화 / 2부. 새벽
    r"(?i:chapter)\s+\d{1,4}\b.*",                              # Chapter 3
    r"#{1,6}\s+\S.*",                                           # # 마크다운 제목
    r"(?:프롤로그|에필로그|서장|종장|외전)(?:[\s.:].*)?",
)
MAX_HEADING_CHARS = 40


# ---------------------------------------------------------------- 문장 분리기

Span = tuple[int, int]


class SentenceSplitter(Protocol):
    name: str

    def split_many(self, texts: Sequence[str]) -> list[list[Span]]:
        """각 문단 텍스트를 문장 (start, end) 목록으로 나눈다. 위치는 문단 텍스트 기준."""
        ...


class RegexSentenceSplitter:
    """의존성 없는 간단한 분리기: . ! ? … 와 닫는 따옴표 뒤 공백에서 자른다."""

    name = "regex"
    _END = re.compile(r"[.!?。…]+[\"'”’」』)\]]*(?=\s|$)")

    def split_many(self, texts: Sequence[str]) -> list[list[Span]]:
        return [self._split(t) for t in texts]

    def _split(self, text: str) -> list[Span]:
        spans: list[Span] = []
        pos = 0
        for m in self._END.finditer(text):
            spans.append((pos, m.end()))
            pos = m.end()
        spans.append((pos, len(text)))
        return _trim_spans(text, spans)


class KiwiSentenceSplitter:
    """kiwipiepy 문장 분리. 모델은 패키지에 동봉되어 있어 네트워크를 쓰지 않는다."""

    name = "kiwi"
    _kiwi = None
    _lock = threading.Lock()

    @classmethod
    def _get(cls):
        with cls._lock:
            if cls._kiwi is None:
                from kiwipiepy import Kiwi
                cls._kiwi = Kiwi()
            return cls._kiwi

    def split_many(self, texts: Sequence[str]) -> list[list[Span]]:
        if not texts:
            return []
        kiwi = self._get()
        out: list[list[Span]] = []
        for text, sents in zip(texts, kiwi.split_into_sents(list(texts))):
            spans = [(s.start, s.end) for s in sents] or [(0, len(text))]
            out.append(_trim_spans(text, spans))
        return out


def _trim_spans(text: str, spans: Iterable[Span]) -> list[Span]:
    """앞뒤 공백을 걷어내고 빈 문장은 버린다."""
    result: list[Span] = []
    for s, e in spans:
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if e > s:
            result.append((s, e))
    return result


# ---------------------------------------------------------------- 분할기

class Splitter:
    def __init__(
        self,
        extra_section_patterns: Iterable[str] = (),
        sentence_splitter: SentenceSplitter | None = None,
    ) -> None:
        patterns = list(DEFAULT_SECTION_PATTERNS) + list(extra_section_patterns)
        self._heading = re.compile("|".join(f"(?:{p})" for p in patterns))
        self._sentences: SentenceSplitter = sentence_splitter or KiwiSentenceSplitter()

    def is_heading(self, line: str) -> bool:
        s = line.strip()
        return 0 < len(s) <= MAX_HEADING_CHARS and self._heading.fullmatch(s) is not None

    def split(self, doc: Document) -> SplitDocument:
        text = doc.text
        line_starts = _line_starts(text)

        # 1) 줄 단위로 훑으며 장 제목과 문단(비어 있지 않은 줄)을 나눈다.
        chapter_marks: list[tuple[int, str | None, int]] = []   # (index, title, start)
        raw_paras: list[tuple[int, int, int, int | None]] = []  # (line_no, start, end, chapter)
        current_chapter: int | None = None
        for line_no, start in enumerate(line_starts, 1):
            end = line_starts[line_no] - 1 if line_no < len(line_starts) else len(text)
            line = text[start:end]
            if not line.strip():
                continue
            if self.is_heading(line):
                current_chapter = len(chapter_marks) + 1
                chapter_marks.append((current_chapter, line.strip(), start))
                continue
            # 앞뒤 공백 제외한 범위
            s, e = start, end
            while text[s].isspace():
                s += 1
            while text[e - 1].isspace():
                e -= 1
            raw_paras.append((line_no, s, e, current_chapter))

        # 첫 제목 전에 본문이 있으면 그 부분은 0번 장(서두)이다.
        has_chapters = bool(chapter_marks)
        if has_chapters:
            raw_paras = [(ln, s, e, 0 if ch is None else ch) for ln, s, e, ch in raw_paras]
        chapters = _build_chapters(chapter_marks, raw_paras, len(text))
        titles = {c.index: c.title for c in chapters}

        # 2) 문장 분리 (문단 묶음으로 한 번에 호출)
        para_texts = [text[s:e] for _, s, e, _ in raw_paras]
        spans_per_para = self._sentences.split_many(para_texts)

        paragraphs: list[Paragraph] = []
        for p_idx, ((line_no, ps, pe, ch), spans) in enumerate(zip(raw_paras, spans_per_para), 1):
            sentences = []
            for s_idx, (ss, se) in enumerate(spans, 1):
                a, b = ps + ss, ps + se
                loc = Location(
                    doc_id=doc.doc_id,
                    start=a,
                    end=b,
                    line=bisect.bisect_right(line_starts, a),
                    paragraph=p_idx,
                    sentence=s_idx,
                    chapter=ch,
                    chapter_title=titles.get(ch) if ch is not None else None,
                    page=doc.page_of(a),
                )
                sentences.append(Sentence(text=text[a:b], location=loc))
            paragraphs.append(
                Paragraph(index=p_idx, line=line_no, start=ps, end=pe, text=text[ps:pe],
                          chapter=ch, sentences=tuple(sentences))
            )

        result = SplitDocument(document=doc, chapters=tuple(chapters), paragraphs=tuple(paragraphs))
        log_event("split.done", splitter=self._sentences.name, chapters=len(chapters),
                  paragraphs=len(paragraphs), sentences=result.sentence_count)
        return result


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())
    if starts[-1] == len(text) and len(starts) > 1:
        starts.pop()           # 마지막 줄바꿈 뒤의 빈 줄은 세지 않는다
    return starts


def _build_chapters(
    marks: list[tuple[int, str | None, int]],
    raw_paras: list[tuple[int, int, int, int | None]],
    text_len: int,
) -> list[Chapter]:
    if not marks:
        return []
    chapters: list[Chapter] = []
    first_start = marks[0][2]
    if any(ch == 0 for *_, ch in raw_paras):
        chapters.append(Chapter(index=0, title=None, start=0, end=first_start))
    for i, (idx, title, start) in enumerate(marks):
        end = marks[i + 1][2] if i + 1 < len(marks) else text_len
        chapters.append(Chapter(index=idx, title=title, start=start, end=end))
    return chapters
