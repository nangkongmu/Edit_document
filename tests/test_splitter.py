import pytest

from edit_document.reader import document_from_text, read_document
from edit_document.splitter import KiwiSentenceSplitter, RegexSentenceSplitter, Splitter


@pytest.fixture
def regex_splitter():
    return Splitter(sentence_splitter=RegexSentenceSplitter())


def test_headings(regex_splitter):
    s = regex_splitter
    for h in ("1장 낯선 손님", "제 12 화", "2부. 새벽", "Chapter 3", "# 지원 동기", "프롤로그"):
        assert s.is_heading(h), h
    for not_h in ("1장의 사진을 꺼내 든 지은이 웃었다.", "민수는 웃었다.", "3장짜리 보고서"):
        assert not s.is_heading(not_h), not_h


def test_split_novel(novel_path, regex_splitter):
    doc = read_document(novel_path, "D1")
    split = regex_splitter.split(doc)

    # 서두(0) + 1장 + 2장
    assert [c.index for c in split.chapters] == [0, 1, 2]
    assert split.chapters[1].title == "1장 낯선 손님"

    # 모든 문장의 위치로 원문을 잘라 내면 문장 텍스트와 같아야 한다
    for sent in split.sentences():
        loc = sent.location
        assert doc.text[loc.start:loc.end] == sent.text
        assert doc.text.split("\n")[loc.line - 1].find(sent.text) >= 0

    first = next(s for s in split.sentences() if s.text.startswith("민수는 갈색"))
    assert first.location.chapter == 1
    assert first.location.chapter_title == "1장 낯선 손님"
    assert first.location.line == 4
    assert first.location.sentence == 1

    second = next(s for s in split.sentences() if "푸른 눈" in s.text)
    assert second.location.chapter == 2
    assert second.location.sentence == 1
    assert second.location.describe("원고") == "원고 · 2장 다리 위에서 · 5문단 · 9줄"

    # "1장의 사진…" 은 제목이 아니라 2장의 본문
    last = split.paragraphs[-1]
    assert last.text.startswith("1장의 사진")
    assert last.chapter == 2


def test_no_headings_means_no_chapters(regex_splitter):
    split = regex_splitter.split(document_from_text("첫 줄이다. 둘째 문장.\n\n다음 문단.", "D1"))
    assert split.chapters == ()
    assert [p.chapter for p in split.paragraphs] == [None, None]
    assert [s.text for s in split.sentences()] == ["첫 줄이다.", "둘째 문장.", "다음 문단."]


def test_empty_document(regex_splitter):
    split = regex_splitter.split(document_from_text("", "D1"))
    assert split.paragraphs == () and split.sentence_count == 0


def test_regex_splitter_quotes():
    spans = RegexSentenceSplitter().split_many(['"정말이야?" 그가 물었다. 끝'])[0]
    text = '"정말이야?" 그가 물었다. 끝'
    assert [text[a:b] for a, b in spans] == ['"정말이야?"', "그가 물었다.", "끝"]


@pytest.mark.kiwi
def test_kiwi_splitter(novel_path):
    doc = read_document(novel_path, "D1")
    split = Splitter(sentence_splitter=KiwiSentenceSplitter()).split(doc)
    texts = [s.text for s in split.sentences()]
    assert "민수는 갈색 눈을 가진 스무 살 청년이었다." in texts
    assert "그는 작은 서점에서 일했다." in texts
    for sent in split.sentences():
        assert doc.text[sent.location.start:sent.location.end] == sent.text
