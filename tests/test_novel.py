"""5단계: 소설 도메인 — 5a 인물 속성·이름 / 5b 시간·위치·사망 / 5c 변화 vs 모순."""

from pathlib import Path

import pytest

from edit_document.characters import apply_characters, detect_names, parse_character_lines
from edit_document.domain import DomainPack, DomainPackError
from edit_document.models import VerdictLabel
from edit_document.normalize import native_compound, normalize_value
from edit_document.packs import builtin_pack, builtin_pack_ids
from edit_document.pipeline import AnalysisSession
from edit_document.rules import RuleExtractor
from edit_document.rules.extractor import TIMELINE_SUBJECT
from edit_document.samples import sample_characters, sample_files

CORPUS = Path(__file__).parent.parent / "eval" / "corpus" / "novel"
CHARS = {"민수": ("김민수", "민수 씨"), "지은": (), "태호": ()}


@pytest.fixture(scope="module")
def pack():
    return builtin_pack("novel")


def _run(pack, *texts, characters=CHARS):
    with AnalysisSession(pack, RuleExtractor(), characters=characters) as s:
        for t in texts:
            s.add_text(t)
        facts = s.store.facts()
        result = s.analyze()
    return facts, result.verdicts


def _tuples(facts):
    return {(f.subject, f.attribute, f.qualifier, f.compare_value) for f in facts}


def _verdict(verdicts, subject, attribute):
    found = [v for v in verdicts if v.pair.a.subject == subject and v.pair.a.attribute == attribute]
    assert found, f"{subject}/{attribute} 판정 없음"
    return found


# ---------------------------------------------------------------- 팩·스키마

def test_novel_pack_loads(pack):
    assert "novel" in builtin_pack_ids()
    ids = {a.id for a in pack.attributes}
    assert ids == {"eye_color", "hair_color", "age", "occupation", "status", "location", "time_jump"}
    assert pack.attribute("hair_color").change_allowed and pack.attribute("occupation").change_allowed
    assert not pack.attribute("eye_color").change_allowed
    assert pack.attribute("status").terminal_value == "사망"
    assert pack.attribute("age").progression == "increasing"
    assert pack.timeline_attributes == ("time_jump",)
    assert pack.attribute("location").qualifier == "scene_time"
    assert pack.name_detection and pack.default_subject == ""


BASE = {"id": "t", "name": "t", "version": 1}


@pytest.mark.parametrize("attr,extra", [
    ({"id": "j", "label": "j", "value_type": "text", "timeline": True}, {}),          # timeline 은 기간만
    ({"id": "a", "label": "a", "value_type": "text", "progression": "increasing"}, {}),  # 숫자만
    ({"id": "a", "label": "a", "value_type": "number", "progression": "down"}, {}),
    ({"id": "s", "label": "s", "terminal_value": ""}, {}),
    ({"id": "l", "label": "l", "qualifier": "scene_time"}, {}),                       # 날짜 패턴 필요
    ({"id": "l", "label": "l"}, {"scene_time_patterns": ["(\\d+월)"]}),               # (?P<time>) 없음
    ({"id": "l", "label": "l"}, {"name_detection": "yes"}),
])
def test_schema_rejects(attr, extra):
    with pytest.raises(DomainPackError):
        DomainPack.from_dict({**BASE, "attributes": [attr], **extra})


# ---------------------------------------------------------------- 정규화

@pytest.mark.parametrize("text,n", [("스무 살", 20), ("스물다섯 살", 25), ("서른", 30), ("열일곱 살", 17),
                                    ("예순 살", 60), ("마흔두", 42)])
def test_native_compound(text, n):
    assert native_compound(text) == n


def test_age_normalization(pack):
    age = pack.attribute("age")
    assert normalize_value("스물세 살", age, pack) == "23"
    assert normalize_value("23살", age, pack) == "23"
    assert normalize_value("세 살", age, pack) == "3"
    assert normalize_value("23세", age, pack) == "23"


def test_color_synonyms(pack):
    eye = pack.attribute("eye_color")
    assert normalize_value("파란", eye, pack) == normalize_value("푸른", eye, pack)
    assert normalize_value("까만", eye, pack) == "검은"
    hair = pack.attribute("hair_color")
    assert normalize_value("금발", hair, pack) == "금색"
    assert normalize_value("하얀", hair, pack) == normalize_value("백발", hair, pack) == "흰"


# ---------------------------------------------------------------- 5a 이름

def test_parse_character_lines():
    assert parse_character_lines("김민수, 민수, 민수 씨\n\n 지은 \n태호,태호,") == {
        "김민수": ("민수", "민수 씨"), "지은": (), "태호": ("태호",)}


def test_apply_characters_fills_name_patterns(pack):
    p2 = apply_characters(pack, {"민수": ("김민수",)})
    assert p2 is not pack and pack.subject_patterns == ()          # 원래 팩은 그대로
    assert p2.canonical_subject("김민수") == "민수"
    assert all("{NAME}" not in p for p in p2.attribute("status").patterns)
    assert apply_characters(pack, {}) is pack


def test_aliases_merge_subjects(pack):
    facts, _ = _run(pack, "김민수는 갈색 눈을 가졌다.", "민수 씨는 스무 살이었다.")
    assert {f.subject for f in facts} == {"민수"}


@pytest.mark.kiwi
def test_detect_names(pack):
    text = ("민수는 서점에서 일했다. 민수가 웃었다. 지은이 들어왔다. 지은은 민수에게 말했다. "
            "부산에 비가 왔다. 부산에서 기차를 탔다. 그는 부산이 좋았다.")
    names = detect_names(text, pack)
    assert "민수" in names and "지은" in names
    assert "부산" not in names                         # 장소처럼 쓰인 고유명사는 뺀다


@pytest.mark.kiwi
def test_names_detected_automatically_in_session(pack):
    text = "민수는 갈색 눈을 가졌다. 민수가 웃었다.\n지은은 민수의 푸른 눈을 바라보았다."
    facts, verdicts = _run(pack, text, characters=None)
    assert ("민수", "eye_color", None, "갈색") in _tuples(facts)
    assert _verdict(verdicts, "민수", "eye_color")[0].label is VerdictLabel.CONTRADICTION


# ---------------------------------------------------------------- 5a 속성 추출

def test_attribute_extraction(pack):
    facts, _ = _run(pack, "민수는 갈색 눈을 가진 스무 살 청년이었다. 민수는 서점 직원이었다. "
                          "지은은 금발 머리를 쓸어 넘겼다. 태호의 눈은 회색이었다. 태호는 서른세 살이었다.")
    assert _tuples(facts) == {
        ("민수", "eye_color", None, "갈색"),
        ("민수", "age", None, "20"),
        ("민수", "occupation", None, "서점 직원"),
        ("지은", "hair_color", None, "금색"),
        ("태호", "eye_color", None, "회색"),
        ("태호", "age", None, "33"),
    }


@pytest.mark.parametrize("text", [
    "민수는 하얀 눈이 내리는 거리를 걸었다.",       # 눈(雪)
    "민수는 두 살 아래 동생이 있었다.",              # 상대 나이
    "민수는 열 살 때 바다를 처음 보았다.",           # 과거 나이
    "민수는 눈물을 흘렸다.",
    "민수의 아버지가 죽었다.",                       # 다른 사람의 사망
    "지은은 민수가 죽었다고 생각했다.",              # 생각·전언
    "그날 밤 민수는 부산에 있었다.",                 # 날짜를 모르는 장소는 비교하지 않는다
    "누군가 갈색 눈으로 쳐다보았다.",                # 인물 없음 → 버림 (default_subject 없음)
])
def test_not_extracted(pack, text):
    facts, _ = _run(pack, text)
    assert facts == []


# ---------------------------------------------------------------- 5b 위치·사망

def test_same_date_two_places(pack):
    _, verdicts = _run(pack, "1장\n3월 5일 밤, 민수는 부산에 있었다.",
                             "2장\n3월 5일 밤, 민수는 서울에 있었다.")
    v = _verdict(verdicts, "민수", "location")[0]
    assert v.label is VerdictLabel.CONTRADICTION and v.pair.a.qualifier == "3월 5일 밤"
    assert v.pair.cross_document


def test_different_dates_are_not_compared(pack):
    _, verdicts = _run(pack, "3월 5일 밤, 민수는 부산에 있었다.\n3월 6일 밤, 민수는 서울에 있었다.")
    assert not [v for v in verdicts if v.pair.a.attribute == "location"]


def test_scene_date_resets_at_new_chapter(pack):
    facts, _ = _run(pack, "1장\n3월 5일 밤, 민수는 부산에 있었다.\n2장\n민수는 서울에 있었다.")
    assert [f.value for f in facts if f.attribute == "location"] == ["부산"]


def test_movement_is_change(pack):
    _, verdicts = _run(pack, "3월 5일 아침, 민수는 서울에 있었다. 민수는 기차를 타고 부산으로 향했다.")
    assert _verdict(verdicts, "민수", "location")[0].label is VerdictLabel.CHANGE


def test_appears_after_death(pack):
    _, verdicts = _run(pack, "1장\n태호가 웃었다. 그해 겨울 태호가 숨을 거두었다.\n2장\n태호가 문을 열고 들어왔다.")
    v = _verdict(verdicts, "태호", "status")
    contra = [x for x in v if x.label is VerdictLabel.CONTRADICTION]
    assert contra and contra[0].pair.a.compare_value == "사망" and contra[0].pair.b.value == "들어왔다"


def test_death_at_the_end_is_normal(pack):
    _, verdicts = _run(pack, "태호가 웃었다. 태호가 말했다. 태호가 숨을 거두었다.")
    assert all(v.label is not VerdictLabel.CONTRADICTION for v in verdicts)


def test_flashback_after_death_is_not_contradiction(pack):
    _, verdicts = _run(pack, "태호가 숨을 거두었다.\n어린 시절의 기억 속에서 태호가 웃었다.")
    v = _verdict(verdicts, "태호", "status")
    assert all(x.label is not VerdictLabel.CONTRADICTION for x in v)
    assert any(x.label is VerdictLabel.CHANGE for x in v)


def test_flashback_chapter_title(pack):
    _, verdicts = _run(pack, "1장 끝\n태호가 숨을 거두었다.\n2장 회상\n태호가 웃었다.")
    assert all(x.label is not VerdictLabel.CONTRADICTION for x in _verdict(verdicts, "태호", "status"))


# ---------------------------------------------------------------- 5c 변화 vs 모순

def test_age_after_time_jump_is_change(pack):
    _, verdicts = _run(pack, "1장\n민수는 스무 살이었다.\n2장\n3년이 흘렀다. 민수는 스물세 살이 되었다.")
    v = _verdict(verdicts, "민수", "age")[0]
    assert v.label is VerdictLabel.CHANGE and "3년" in v.reason


@pytest.mark.parametrize("second,band", [
    ("3년이 흘렀다. 민수는 스물다섯 살이 되었다.", "high"),   # 3년 흘렀는데 5살 차이
    ("3년이 흘렀다. 민수는 스무 살이었다.", "high"),          # 시간이 흘렀는데 같은 나이
    ("3년이 흘렀다. 민수는 스물네 살이었다.", "low"),         # 1살 어긋남 → 확인 필요
    ("민수는 열아홉 살이었다.", "high"),                       # 회상 표현 없이 줄어듦
    ("민수는 스물두 살이었다.", "medium"),                     # 시간 흐름 표시 없이 늘어남
])
def test_age_contradictions(pack, second, band):
    _, verdicts = _run(pack, "1장\n민수는 스무 살이었다.\n2장\n" + second)
    v = _verdict(verdicts, "민수", "age")[0]
    assert v.label is VerdictLabel.CONTRADICTION
    assert v.band.value == band


def test_age_in_flashback_is_change(pack):
    _, verdicts = _run(pack, "민수는 스무 살이었다.\n어린 시절, 민수는 일곱 살이었다.")
    assert _verdict(verdicts, "민수", "age")[0].label is VerdictLabel.CHANGE


def test_timeline_facts_are_not_compared(pack):
    facts, verdicts = _run(pack, "3년이 흘렀다. 다시 5년이 지났다.")
    assert {f.subject for f in facts} == {TIMELINE_SUBJECT}
    assert verdicts == []


def test_hair_dye_is_change_but_eye_color_is_not(pack):
    _, verdicts = _run(pack, "지은은 금발 머리였다. 지은의 눈은 회색이었다.\n"
                             "지은은 머리를 검은색으로 염색했다. 지은은 푸른 눈을 깜박였다.")
    assert _verdict(verdicts, "지은", "hair_color")[0].label is VerdictLabel.CHANGE
    assert _verdict(verdicts, "지은", "eye_color")[0].label is VerdictLabel.CONTRADICTION


def test_change_allowed_lowers_confidence(pack):
    _, verdicts = _run(pack, "민수는 의사였다.\n민수는 교사였다.")
    v = _verdict(verdicts, "민수", "occupation")[0]
    assert v.label is VerdictLabel.CONTRADICTION and v.band.value != "high"


# ---------------------------------------------------------------- 샘플·평가 묶음

def test_novel_samples_planted_inconsistencies(pack):
    with AnalysisSession(pack, RuleExtractor(),
                         characters=parse_character_lines(sample_characters("novel"))) as s:
        for p in sample_files("novel"):
            s.add_file(p)
        report = s.analyze().report
    contra = {(f["subject"], f["attribute"]) for f in report["findings"] if f["label"] == "contradiction"}
    assert contra == {("이안", "eye_color"), ("이안", "location"), ("이안", "age"), ("해담", "status")}
    changes = {(f["subject"], f["attribute"]) for f in report["findings"] if f["label"] == "change"}
    assert ("노을", "hair_color") in changes and ("노을", "age") in changes   # 염색·시간 경과
    assert sample_files("novel") and all(not p.name.startswith("_") for p in sample_files("novel"))


@pytest.mark.parametrize("set_name", ["set1", "set2"])
def test_novel_corpus_has_no_false_positive(pack, set_name):
    d = CORPUS / set_name
    texts = [p.read_text(encoding="utf-8") for p in sorted(d.glob("*.txt"))]
    _, verdicts = _run(pack, *texts, characters=None)
    assert [v for v in verdicts if v.label is VerdictLabel.CONTRADICTION] == []
