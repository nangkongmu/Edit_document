"""2b: 표기 정규화."""

import pytest

from edit_document.domain import AttributeSpec, DomainPack
from edit_document.normalize import (
    Normalizer,
    duration_days,
    money_won,
    normalize_value,
    number_of,
)
from edit_document.packs import builtin_pack
from edit_document.pipeline import AnalysisSession
from edit_document.rules import RuleExtractor


@pytest.fixture(scope="module")
def pack():
    return builtin_pack("resume")


def _norm(pack, attr_id, value):
    return normalize_value(value, pack.attribute(attr_id), pack)


@pytest.mark.parametrize("value,expected", [
    ("3개월", "P90D"), ("석 달", "P90D"), ("석달", "P90D"), ("세 달", "P90D"), ("3 개월", "P90D"),
    ("넉 달", "P120D"), ("반년", "P180D"), ("6개월", "P180D"), ("1년", "P365D"), ("일 년", "P365D"),
    ("1년 반", "P547.5D"), ("8주", "P56D"), ("1.5개월", "P45D"), ("두 주", "P14D"),
])
def test_duration(pack, value, expected):
    assert _norm(pack, "period", value) == expected


@pytest.mark.parametrize("value,expected", [
    ("30%", "30%"), ("30 %", "30%"), ("30퍼센트", "30%"), ("30프로", "30%"), ("12.50%", "12.5%"),
])
def test_percent(pack, value, expected):
    assert _norm(pack, "metric", value) == expected


@pytest.mark.parametrize("value,expected", [
    ("5명", "5"), ("다섯 명", "5"), ("5인", "5"), ("4 명", "4"), ("열 명", "10"),
])
def test_quantity(pack, value, expected):
    assert _norm(pack, "team_size", value) == expected


@pytest.mark.parametrize("value,expected", [
    ("리더", "팀장"), ("조장", "팀장"), ("PL", "팀장"), ("팀장", "팀장"), ("팀원", "팀원"), ("PM", "pm"),
])
def test_role_synonyms(pack, value, expected):
    assert _norm(pack, "role", value) == expected


@pytest.mark.parametrize("value,expected", [
    ("1,200만 원", 12_000_000), ("1억 2천만 원", 120_000_000), ("1천2백만원", 12_000_000),
    ("1.5억", 150_000_000), ("3,000,000원", 3_000_000), ("만 원", 10_000), ("오백원", None),
])
def test_money(value, expected):
    assert money_won(value) == expected


def test_money_and_date_types():
    attrs = [
        {"id": "fee", "label": "금액", "value_type": "money"},
        {"id": "start", "label": "시작일", "value_type": "date"},
    ]
    pack = DomainPack.from_dict({"id": "t", "name": "t", "attributes": attrs})
    assert normalize_value("1,200만 원", pack.attribute("fee"), pack) == "12000000원"
    assert normalize_value("2023년 3월", pack.attribute("start"), pack) == "2023-03"
    assert normalize_value("2023.03.05", pack.attribute("start"), pack) == "2023-03-05"
    assert normalize_value("2023.13", pack.attribute("start"), pack) is None


def test_unparseable_returns_none(pack):
    assert _norm(pack, "period", "몇 달") is None
    assert _norm(pack, "metric", "절반") is None


def test_helpers():
    assert duration_days("P90D") == 90
    assert duration_days("3개월") is None
    assert number_of("30%") == 30 and number_of("5") == 5 and number_of("12000000원") == 12_000_000


def test_subject_unification(pack):
    n = Normalizer(pack)
    assert n.subject("스마트 재고 관리") == "스마트 재고 관리"
    assert n.subject("스마트  재고관리") == "스마트 재고 관리"     # 공백 차이 → 처음 표기
    assert n.subject("shopmate") == "shopmate"
    assert n.subject("ShopMate") == "shopmate"


def test_session_stores_normalized(pack):
    with AnalysisSession(pack, RuleExtractor()) as s:
        s.add_text("'스마트 재고 관리' 프로젝트는 석 달 동안 진행했습니다. 리더 역할을 맡았습니다.")
        s.add_text("'스마트 재고관리' 프로젝트를 3개월 동안 했습니다. 비용도 30% 줄였습니다.")
        period = s.store.facts(attribute="period")
        assert [(f.subject, f.value, f.normalized) for f in period] == [
            ("스마트 재고 관리", "석 달", "P90D"),
            ("스마트 재고 관리", "3개월", "P90D"),
        ]
        assert s.store.facts(attribute="role")[0].normalized == "팀장"
        assert s.store.facts(attribute="metric")[0].qualifier == "비용"


def test_attribute_synonym_beats_pack_synonym():
    pack = DomainPack.from_dict({
        "id": "t", "name": "t", "synonyms": {"A": "global"},
        "attributes": [{"id": "x", "label": "x", "synonyms": {"A": "local"}}],
    })
    assert normalize_value("A", pack.attribute("x"), pack) == "local"
    assert isinstance(pack.attribute("x"), AttributeSpec)
