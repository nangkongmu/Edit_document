"""1단계 완료 기준: 샘플 문서 → Fact 저장·조회."""

import logging

import pytest

from edit_document.engines import NetworkNotAllowed, validate_facts
from edit_document.log import UnsafeLogValue, log_event, setup_logging
from edit_document.models import Fact, Location
from edit_document.pipeline import AnalysisSession
from edit_document.splitter import RegexSentenceSplitter
from helpers import NetworkExtractor, PatternExtractor, make_docx, novel_pack


@pytest.fixture
def session():
    with AnalysisSession(novel_pack(), PatternExtractor(),
                         sentence_splitter=RegexSentenceSplitter()) as s:
        yield s


def test_sample_document_to_facts(session, novel_path):
    result = session.add_file(novel_path, label="원고")
    assert result.doc_id == "D1"

    eyes = session.store.facts(subject="민수", attribute="eye_color")
    assert [f.value for f in eyes] == ["갈색", "푸른"]
    first, second = eyes
    assert first.location.chapter_title == "1장 낯선 손님"
    assert second.location.chapter_title == "2장 다리 위에서"
    assert first.evidence == "민수는 갈색 눈을 가진 스무 살 청년이었다."
    # 근거 문장 = 원문에서 위치로 잘라 낸 문자열
    text = result.split.document.text
    assert text[second.location.start:second.location.end] == second.evidence

    age = session.store.facts(attribute="age")
    assert [f.value for f in age] == ["스무"]


def test_multiple_documents_and_aliases(session, tmp_path):
    p = tmp_path / "second.docx"
    p.write_bytes(make_docx(["민수의 검은 눈이 반짝였다."]))
    session.add_text("김민수는 갈색 눈을 깜빡였다.", label="메모")
    r2 = session.add_file(p, label="외전")
    assert r2.doc_id == "D2"
    eyes = session.store.facts(subject="민수", attribute="eye_color")   # "김민수" → "민수" 로 통합
    assert [(f.location.doc_id, f.value) for f in eyes] == [("D1", "갈색"), ("D2", "검은")]
    assert session.store.documents() == [("D1", "메모", "txt"), ("D2", "외전", "docx")]


def test_network_engine_refused_in_local_mode():
    with pytest.raises(NetworkNotAllowed):
        AnalysisSession(novel_pack(), NetworkExtractor())


def test_validate_facts_drops_bad_output(session):
    split = session.add_text("민수는 갈색 눈이다.").split
    good_loc = next(split.sentences()).location
    bad_loc = Location(doc_id="D1", start=0, end=10_000, line=1, paragraph=1, sentence=1)
    facts = [
        Fact("민수", "eye_color", "갈색", good_loc, "e"),
        Fact("민수", "not_in_pack", "x", good_loc, "e"),     # 팩에 없는 항목
        Fact("민수", "eye_color", "갈색", bad_loc, "e"),     # 범위 밖 위치
        Fact(" ", "eye_color", "갈색", good_loc, "e"),       # 빈 대상
        Fact("민수", "eye_color", "갈색", good_loc, "e", confidence=1.5),
    ]
    assert validate_facts(facts, session.pack, split) == facts[:1]


def test_logs_contain_no_body_or_filename(novel_path, caplog):
    setup_logging()
    with caplog.at_level(logging.INFO, logger="edit_document"):
        with AnalysisSession(novel_pack(), PatternExtractor(),
                             sentence_splitter=RegexSentenceSplitter()) as s:
            s.add_file(novel_path, label="원고")
    assert caplog.records, "처리 로그가 남아야 한다"
    joined = "\n".join(r.getMessage() for r in caplog.records)
    for secret in ("민수", "갈색", "novel_sample", "원고", str(novel_path.parent)):
        assert secret not in joined
    assert "ingest.done" in joined and "facts=" in joined


def test_log_event_rejects_text():
    with pytest.raises(UnsafeLogValue):
        log_event("x", snippet="민수는 갈색 눈을 가졌다")
    with pytest.raises(UnsafeLogValue):
        log_event("x", path="C:/Users/me/secret.txt")
