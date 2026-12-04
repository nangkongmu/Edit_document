import pytest

from edit_document.models import Document, Fact, Location
from edit_document.store import FactStore


def _fact(doc_id, subject, attr, value, start):
    loc = Location(doc_id=doc_id, start=start, end=start + 5, line=1, paragraph=1, sentence=1,
                   chapter=3, chapter_title="3장")
    return Fact(subject=subject, attribute=attr, value=value, location=loc, evidence="근거 문장",
                extractor="t")


@pytest.fixture
def store():
    with FactStore() as s:
        s.add_document(Document("D1", "자소서1", "txt", "x" * 100))
        s.add_document(Document("D2", "자소서2", "txt", "x" * 100))
        yield s


def test_add_and_query(store):
    saved = store.add_facts([
        _fact("D2", "프로젝트 A", "period", "4개월", 10),
        _fact("D1", "프로젝트 A", "period", "3개월", 50),
        _fact("D1", "프로젝트 A", "period", "석 달", 5),
        _fact("D1", "프로젝트 B", "role", "팀장", 20),
    ])
    assert all(f.fact_id is not None for f in saved)
    assert store.count() == 4

    period = store.facts(subject="프로젝트 A", attribute="period")
    # 문서 올린 순서(D1 → D2), 같은 문서 안에서는 위치 순서
    assert [(f.location.doc_id, f.value) for f in period] == [("D1", "석 달"), ("D1", "3개월"), ("D2", "4개월")]
    assert period[0].location.chapter_title == "3장"

    assert store.subjects() == ["프로젝트 A", "프로젝트 B"]
    assert store.attributes("프로젝트 B") == ["role"]
    assert store.get_fact(saved[0].fact_id) == saved[0]
    assert store.label_of("D2") == "자소서2"


def test_remove_document_cascades(store):
    store.add_facts([_fact("D1", "A", "period", "3개월", 0), _fact("D2", "A", "period", "4개월", 0)])
    store.remove_document("D1")
    assert [f.location.doc_id for f in store.facts()] == ["D2"]
    store.clear()
    assert store.count() == 0 and store.documents() == []


def test_file_db_refused(tmp_path):
    with pytest.raises(ValueError):
        FactStore(str(tmp_path / "plain.db"))
