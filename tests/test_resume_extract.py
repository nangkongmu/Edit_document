"""2a: 자소서 도메인 팩 + 규칙 추출기."""

from pathlib import Path

import pytest

from edit_document.domain import DomainPackError
from edit_document.packs import builtin_pack, builtin_pack_ids, load_pack
from edit_document.pipeline import AnalysisSession
from edit_document.rules import RuleExtractor
from edit_document.rules.extractor import strip_particles

CORPUS = Path(__file__).parent.parent / "eval" / "corpus" / "resume" / "set1"


@pytest.fixture(scope="module")
def pack():
    return builtin_pack("resume")


def _facts(pack, *texts):
    with AnalysisSession(pack, RuleExtractor()) as s:
        for t in texts:
            s.add_text(t)
        return s.store.facts()


def _tuples(facts):
    return {(f.subject, f.attribute, f.qualifier, f.value) for f in facts}


def test_builtin_pack_loads(pack):
    assert "resume" in builtin_pack_ids()
    assert {a.id for a in pack.attributes} == {"period", "metric", "team_size", "teammates", "role"}
    assert pack.default_subject == "지원자"
    assert pack.attribute("metric").qualifier == "preceding_word"


def test_bad_yaml(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("id: [unclosed", encoding="utf-8")
    with pytest.raises(DomainPackError):
        load_pack(p)
    p.write_text("!!python/object/apply:os.system ['echo hi']", encoding="utf-8")
    with pytest.raises(DomainPackError):            # safe_load 는 파이썬 객체 생성을 거부
        load_pack(p)


def test_corpus_resume_a(pack):
    facts = _facts(pack, (CORPUS / "resume_a.txt").read_text(encoding="utf-8"))
    assert _tuples(facts) == {
        ("스마트 재고 관리", "role", None, "팀장"),
        ("스마트 재고 관리", "period", None, "3개월"),
        ("스마트 재고 관리", "teammates", None, "5명"),
        ("스마트 재고 관리", "metric", "비용", "30%"),
        ("스마트 재고 관리", "metric", "시간", "40%"),
        ("ShopMate", "team_size", None, "4인"),
        ("ShopMate", "role", None, "팀원"),
        ("ShopMate", "period", None, "6개월"),
        ("ShopMate", "metric", "만족도", "25%"),
        ("ShopMate", "metric", "오류", "15%"),
    }
    # 값 위치가 원문과 정확히 맞는다
    text = (CORPUS / "resume_a.txt").read_text(encoding="utf-8")
    for f in facts:
        assert text[f.value_start:f.value_end] == f.value


def test_corpus_resume_c_list_style(pack):
    facts = _facts(pack, (CORPUS / "resume_c.txt").read_text(encoding="utf-8"))
    t = _tuples(facts)
    assert ("스마트 재고 관리", "period", None, "3개월") in t
    assert ("ShopMate", "metric", "만족도", "25%") in t       # "만족도"의 '도'를 떼지 않음
    assert ("코드가든", "period", None, "1년") in t


def test_subject_rules(pack):
    # 문서가 다르면 대상이 이어지지 않는다 (같은 문서에 제목이 없으면 문서 전체가 한 범위)
    facts = _facts(pack, "6개월간 'ShopMate' 서비스를 개발했습니다.", "물류센터에서 2년 동안 일했습니다.")
    by_value = {f.value: f for f in facts}
    assert by_value["6개월"].subject == "ShopMate"         # 값 뒤에 나오는 대상
    assert by_value["2년"].subject == "지원자"              # 대상 없음 → 기본 대상
    assert by_value["2년"].confidence < by_value["6개월"].confidence


def test_subject_resets_at_new_section(pack):
    facts = _facts(pack, "1. 경험\n'알파' 프로젝트를 했습니다.\n3개월 동안 진행했습니다.\n2. 기타\n4개월 동안 쉬었습니다.")
    by_value = {f.value: f.subject for f in facts}
    assert by_value == {"3개월": "알파", "4개월": "지원자"}


@pytest.mark.parametrize("text", [
    "3개월 후 입사했습니다.",
    "2023년 동안 공부했습니다.",
    "팀원들과 회의했습니다.",
    "팀원을 설득했습니다.",
    "2명의 팀원이 이탈했습니다.",
    "점유율이 5%p 올랐습니다.",
])
def test_not_extracted(pack, text):
    assert _facts(pack, text) == []


@pytest.mark.parametrize("text,attr,value", [
    ("석 달 동안 개발했다.", "period", "석 달"),
    ("1년 반 동안 운영했다.", "period", "1년 반"),
    ("8주 만에 완성했다.", "period", "8주"),
    ("다섯 명의 팀원과 함께했다.", "teammates", "다섯 명"),
    ("팀원 4명과 함께 만들었다.", "teammates", "4명"),
    ("여섯 명이 함께한 프로젝트였다.", "team_size", "여섯 명"),
    ("팀원 6명 | 백엔드", "team_size", "6명"),
    ("4인 팀, 백엔드 담당", "team_size", "4인"),
    ("(팀장, 백엔드)", "role", "팀장"),
    ("5명으로 구성된 팀이었다.", "team_size", "5명"),
    ("리더 역할을 맡아 이끌었다.", "role", "리더"),
    ("팀원으로 참여했다.", "role", "팀원"),
    ("비용을 12.5퍼센트 줄였다.", "metric", "12.5퍼센트"),
])
def test_value_patterns(pack, text, attr, value):
    facts = _facts(pack, text)
    assert [(f.attribute, f.value) for f in facts] == [(attr, value)]


@pytest.mark.parametrize("word,expected", [
    ("만족도가", "만족도"), ("만족도", "만족도"), ("비용도", "비용"), ("시간을", "시간"),
    ("속도를", "속도"), ("매출이", "매출"), ("오류는", "오류"),
])
def test_strip_particles(word, expected):
    assert strip_particles(word) == expected


def test_qualifier_skips_stopwords(pack):
    facts = _facts(pack, "'알파' 프로젝트에서 비용을 전년 대비 약 30% 절감했다.")
    assert [(f.qualifier, f.value) for f in facts] == [("비용", "30%")]


# ---------------------------------------------------------------- v3 (보류 묶음 set3 의 원인)

@pytest.mark.parametrize("text,subject", [
    ("MediNote는 병원 예약 앱입니다. 개발 기간은 10주였습니다.", "MediNote"),        # 따옴표 없는 영어 이름
    ("한빛물류에서 6개월간 인턴으로 일했습니다.", "한빛물류"),                       # 인턴 근무처
    ("한빛물류 물류운영팀 인턴 (2023.01 ~ 2023.06, 6개월)", "한빛물류"),            # 목록형 근무처
    ("캠퍼스 중고장터 웹사이트를 3개월 동안 운영했습니다.", "캠퍼스 중고장터 웹사이트"),  # 문장 첫머리 서비스 이름
    ("축제 굿즈 판매 (학생회) — 2개월, 회계 담당", "축제 굿즈 판매"),               # 목록 항목 + 줄표
])
def test_unquoted_subjects(pack, text, subject):
    facts = _facts(pack, text)
    assert facts and {f.subject for f in facts} == {subject}


@pytest.mark.parametrize("text", [
    "React로 3개월 동안 화면을 만들었습니다.",        # 기술 이름은 대상이 아님
    "PM으로 3개월 동안 참여했습니다.",               # 대문자 약어
    "이 서비스는 3개월 동안 운영되었습니다.",         # 지시어 + 서비스
])
def test_not_subjects(pack, text):
    assert {f.subject for f in _facts(pack, text) if f.attribute == "period"} == {"지원자"}


@pytest.mark.parametrize("text,expected", [
    ("MediNote 앱 — 산학협력, 10주, 4명, 팀장",
     {("period", "10주"), ("team_size", "4명"), ("role", "팀장")}),
    ("저는 팀장을 맡아 총 4명이 함께 일했습니다.", {("role", "팀장"), ("team_size", "4명")}),
    ("개발 기간은 10주였고 성과가 좋았습니다.", {("period", "10주")}),
    ("기간: 2년 / 인원: 5명 / 역할: PM", {("period", "2년"), ("team_size", "5명"), ("role", "PM")}),
])
def test_list_values(pack, text, expected):
    assert {(f.attribute, f.value) for f in _facts(pack, text)} == expected


def test_list_values_skip_dates_and_counts(pack):
    # 연도·"3년 후"·문장 속 숫자 명수는 목록 값이 아니다
    assert _facts(pack, "2023년, 3년 후 입사했고 회의에 4명씩 참석했다.") == []


def test_qualifier_v3(pack):
    facts = _facts(pack, "'알파' 프로젝트에서 매출이 전년보다 15% 늘었고 출고 오류율을 30% 줄였다.")
    assert {(f.qualifier, f.value) for f in facts} == {("매출", "15%"), ("오류", "30%")}


# ---------------------------------------------------------------- v4 (보류 묶음 set4 의 원인)

def test_subject_from_section_heading(pack):
    text = ("■ 프로젝트\n1) Pocket Tutor — 수학 학습 앱\n - 기간: 3개월 / 인원: 5명\n"
            "2) 안부 확인 서비스 — 복지관 협력\n - 기간: 6주 / 인원: 3명\n")
    facts = _facts(pack, text)
    assert {(f.subject, f.value) for f in facts} == {
        ("Pocket Tutor", "3개월"), ("Pocket Tutor", "5명"),
        ("안부 확인 서비스", "6주"), ("안부 확인 서비스", "3명")}


def test_heading_without_subject_resets(pack):
    facts = _facts(pack, "1) Pocket Tutor — 앱\n3개월 동안 개발했다.\n■ 기타\n4개월 동안 쉬었다.")
    assert {f.value: f.subject for f in facts} == {"3개월": "Pocket Tutor", "4개월": "지원자"}


@pytest.mark.parametrize("text", [
    "'알파' 앱은 출시 한 달 만에 사용자가 늘었다.",
    "'알파' 앱은 정식 출시 후 두 달 만에 흑자를 냈다.",
    "'알파' 앱은 도입 후 3개월 동안 오류가 없었다.",
])
def test_time_after_launch_is_not_period(pack, text):
    assert [f for f in _facts(pack, text) if f.attribute == "period"] == []


def test_role_followed_by_period(pack):
    facts = _facts(pack, "'알파' 앱 개발에서 팀장으로 석 달간 일정을 관리했다.")
    assert {(f.attribute, f.value) for f in facts} == {("role", "팀장"), ("period", "석 달")}
    assert [f for f in _facts(pack, "팀원으로 구성된 조직이었다.") if f.attribute == "role"] == []
