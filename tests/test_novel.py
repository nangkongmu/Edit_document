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
    assert ids == {"eye_color", "hair_color", "age", "occupation", "status", "location", "time_jump",
                   "count", "fur_color", "season", "role_name"}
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
    # v5: '눈이 내리는' 은 계절(겨울) 단서로는 읽는다 — 인물의 눈 색·나이 등으로 읽지 않는지만 본다
    assert [f for f in facts if f.attribute != "season"] == []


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


# ---------------------------------------------------------------- 소설 규칙 v3

@pytest.mark.kiwi
def test_detect_names_split_by_kiwi(pack):
    # Kiwi 사전에 없어 한 글자씩 쪼개지는 이름 (서/윤, 이/안)
    assert "서윤" in detect_names("서윤은 창문을 열었다. 서윤이 웃었다.", pack)
    assert "이안" in detect_names("이안은 역으로 갔다. 이안의 가방이 무거웠다. 이안은 앉았다.", pack)


@pytest.mark.kiwi
def test_detect_names_listed_and_title(pack):
    assert "하람" in detect_names("인물: 하람\n- 나이: 34세", pack)            # 설정 목록은 한 번이면 된다
    # '의' 로만 쓰인 말(작품 제목)은 이름이 아니다
    assert "유리해협" not in detect_names("유리해협의 기록 1\n\n유리해협의 기록 2", pack)


@pytest.mark.kiwi
def test_names_counted_across_documents(pack):
    # 문서마다 한 번씩만 나와도 합쳐서 이름으로 찾고, 앞 문서도 다시 뽑는다
    _, verdicts = _run(pack, "서윤은 회색 눈을 가늘게 떴다.", "서윤은 초록 눈을 들었다.", characters=None)
    assert _verdict(verdicts, "서윤", "eye_color")[0].label is VerdictLabel.CONTRADICTION


def test_setting_list_lines(pack):
    facts, _ = _run(pack, "인물: 하람\n- 나이: 34세\n- 눈 색: 갈색\n- 직업: 등대 기술자\n\n"
                          "인물: 도겸\n- 현재 눈 색: 회색\n- 나이: 41",
                    characters={"하람": (), "도겸": ()})
    assert _tuples(facts) == {
        ("하람", "age", None, "34"), ("하람", "eye_color", None, "갈색"),
        ("하람", "occupation", None, "등대 기술자"),
        ("도겸", "eye_color", None, "회색"), ("도겸", "age", None, "41"),
    }


@pytest.mark.parametrize("sentence,value", [
    ("도겸은 항만 경찰이었다.", "항만 경찰"),
    ("민수는 지도 제작자로서 일했다.", "지도 제작자"),
    ("민수는 여전히 등대 기술자였다.", "등대 기술자"),
    ("민수는 경찰이었다.", "경찰"),
    ("민수는 여전히 기자였다.", "기자"),
    ("민수의 눈동자는 검정색이며 깊었다.", "검정색"),
])
def test_v3_value_expressions(pack, sentence, value):
    facts, _ = _run(pack, sentence, characters={"민수": (), "도겸": ()})
    assert value in {f.value for f in facts}
    assert len({f.attribute for f in facts}) == len(facts)             # 겹치는 값을 두 번 뽑지 않는다


def test_negated_occupation_is_not_a_fact(pack):
    facts, _ = _run(pack, "민수는 어부가 아니었다. 오늘은 기자가 아니라 어부로 일하고 있었다.")
    assert [f.value for f in facts if f.attribute == "occupation"] == ["어부"]


def test_clock_time_ignores_daypart(pack):
    _, verdicts = _run(pack, "5월 2일 밤 22:00, 민수는 부산에 있었다.", "5월 2일 22:00, 민수는 서울에 있었다.")
    v = _verdict(verdicts, "민수", "location")[0]
    assert v.label is VerdictLabel.CONTRADICTION and v.pair.a.qualifier == "5월 2일 22:00"


def test_same_day_and_same_time_across_documents(pack):
    facts, verdicts = _run(pack, "6월 12일 19:00, 북쪽 등대.\n\n민수는 해도를 살폈다.",
                                 "같은 날 같은 시각, 남쪽 포구.\n\n민수는 그물을 끌어 올렸다.",
                                 "같은 날 23:00, 동쪽 어시장.\n\n민수는 상인과 이야기했다.")
    got = {(f.value, f.qualifier) for f in facts if f.attribute == "location"}
    assert got == {("북쪽 등대", "6월 12일 19:00"), ("남쪽 포구", "6월 12일 19:00"),
                   ("동쪽 어시장", "6월 12일 23:00")}
    v = _verdict(verdicts, "민수", "location")
    assert len(v) == 1 and v[0].label is VerdictLabel.CONTRADICTION
    assert {v[0].pair.a.value, v[0].pair.b.value} == {"북쪽 등대", "남쪽 포구"}


def test_relative_time_without_earlier_scene_is_dropped(pack):
    facts, _ = _run(pack, "같은 날 23:00, 동쪽 어시장.\n\n민수는 상인과 이야기했다.")
    assert [f for f in facts if f.attribute == "location"] == []


def test_scene_header_place_from_opening_sentence(pack):
    facts, _ = _run(pack, "10월 18일 21:00, 북항 관측소의 창문에 빗물이 흘렀다. 민수는 다이얼을 돌렸다.")
    loc = [f for f in facts if f.attribute == "location"]
    assert [(f.subject, f.value, f.confidence) for f in loc] == [("민수", "북항 관측소", 0.7)]
    assert loc[0].evidence.startswith("10월 18일 21:00")


@pytest.mark.parametrize("text", [
    "3월 5일 밤, 그는 집에 들어갔다. 민수는 잠들었다.",         # 대명사로 시작 → 장소 아님
    "3월 5일 밤, 지은의 방에서 민수는 잠들었다.",               # 인물 이름이 든 말 → 장소 아님
    "3월 5일 밤, 비가 내렸다. 민수는 잠들었다.",                # 문장 → 장소 아님
])
def test_scene_header_place_rejected(pack, text):
    facts, _ = _run(pack, text)
    assert [f for f in facts if f.attribute == "location"] == []


def test_schema_scene_place_needs_place_group():
    attr = {"id": "l", "label": "l", "qualifier": "scene_time"}
    with pytest.raises(DomainPackError):
        DomainPack.from_dict({**BASE, "attributes": [attr], "scene_time_patterns": [r"(?P<time>\d+월)"],
                              "scene_place_patterns": [r"^,(\S+)"]})
    with pytest.raises(DomainPackError):                    # scene_time 항목 없이 장면 장소만
        DomainPack.from_dict({**BASE, "attributes": [{"id": "x", "label": "x"}],
                              "scene_time_patterns": [r"(?P<time>\d+월)"],
                              "scene_place_patterns": [r"^,(?P<place>\S+)"]})


@pytest.mark.parametrize("q,last,expected", [
    ("(같은 날) 23:00", "5월 2일 22:00", "5월 2일 23:00"),
    ("(같은 날)", "5월 2일 22:00", "5월 2일"),
    ("(같은 시각)", "5월 2일 22:00", "5월 2일 22:00"),
    ("(같은 날) 밤", "3월 5일", "3월 5일 밤"),
    ("(같은 날) 23:00", None, None),
    ("5월 3일", "5월 2일 22:00", "5월 3일"),
])
def test_resolve_scene(q, last, expected):
    from edit_document.normalize import resolve_scene
    assert resolve_scene(q, last) == expected


# ---------------------------------------------------------------- 소설 규칙 v4

SETTING = "인물: 민수\n- 나이: 34세\n- 눈 색: 갈색\n\n인물: 지은\n- 나이: 29세"
STORY = "1장\n민수는 서른네 살이었다.\n\n2장\n3년 후\n\n3년이 흘렀다. 민수는 서른일곱 살이 되었다."


def test_looks_like_reference(pack):
    from edit_document.pipeline import looks_like_reference
    assert looks_like_reference(SETTING, pack)
    assert not looks_like_reference(STORY, pack)
    assert not looks_like_reference("인물: 민수\n민수는 웃었다.", pack)        # 한 줄만으로는 아님
    assert not looks_like_reference(SETTING, builtin_pack("resume"))            # 자소서 팩은 설정 문서 없음


def test_setting_document_is_read_first(pack):
    # 설정 문서를 원고 뒤에 올려도 이야기 시작 시점의 기준으로 읽는다 → 34 → (3년) → 37 은 변화
    with AnalysisSession(pack, RuleExtractor(), characters=CHARS) as s:
        s.add_text(STORY, label="원고")
        s.add_text(SETTING, label="설정")
        assert s.store.reference_ids() == {"D2"}
        assert s.store.reading_order() == {"D2": 0, "D1": 1}
        result = s.analyze()
    ages = _verdict(result.verdicts, "민수", "age")
    assert [v.label for v in ages] == [VerdictLabel.CHANGE]
    assert [d["reference"] for d in result.report["documents"]] == [False, True]


def test_reference_can_be_given_explicitly(pack):
    # reference=False 로 주면 올린 순서대로 읽는다: 3년 뒤 설정의 34세 → 나이 그대로라 모순
    with AnalysisSession(pack, RuleExtractor(), characters=CHARS) as s:
        s.add_text(STORY)
        s.add_text(SETTING, reference=False)
        verdicts = s.analyze().verdicts
    assert any(v.label is VerdictLabel.CONTRADICTION for v in _verdict(verdicts, "민수", "age"))


def test_repeated_time_jump_counts_once(pack):
    # "3년 후" 머리말 + "3년이 흘렀다" 본문 = 3년 (6년이 아님)
    _, verdicts = _run(pack, STORY)
    assert [v.label for v in _verdict(verdicts, "민수", "age")] == [VerdictLabel.CHANGE]


def test_separate_time_jumps_still_add_up(pack):
    _, verdicts = _run(pack, "민수는 서른 살이었다.\n\n3년 후\n\n민수는 웃었다.\n\n지은은 걸었다.\n\n태호는 앉았다.\n\n"
                             "3년 후\n\n민수는 서른여섯 살이 되었다.")
    assert [v.label for v in _verdict(verdicts, "민수", "age")] == [VerdictLabel.CHANGE]


def test_setting_document_does_not_pass_scene_time(pack):
    # 설정 문서의 '기준 시점' 날짜는 다음 원고의 '같은 날'로 이어지지 않는다
    facts, _ = _run(pack, "인물: 민수\n- 나이: 34세\n기준 시점: 5월 2일 22:00, 북쪽 등대.\n\n민수는 웃었다.",
                    "같은 날 23:00, 동쪽 어시장.\n\n민수는 상인과 이야기했다.")
    assert [f for f in facts if f.attribute == "location" and f.location.doc_id == "D2"] == []


def test_schema_rejects_bad_reference_pattern():
    with pytest.raises(DomainPackError):
        DomainPack.from_dict({**BASE, "attributes": [{"id": "x", "label": "x"}],
                              "reference_doc_patterns": ["(unclosed"]})


def test_black_eye_spelling(pack):
    facts, _ = _run(pack, "민수는 검정 눈을 가늘게 떴다.")
    assert ("민수", "eye_color", None, "검은") in _tuples(facts)


# ---------------------------------------------------------------- 소설 규칙 v5 (개수·털 색·계절·직함 이름)
# 문장은 이 테스트용으로 새로 쓴 것이다 (평가 묶음의 글을 옮기지 않음).

V5_CHARS = {"하린": (), "두부": (), "강태석": ()}


def _contradictions(verdicts, attribute):
    return [v for v in verdicts if v.pair.a.attribute == attribute and v.label is VerdictLabel.CONTRADICTION]


def _labels(verdicts, attribute):
    return [v.label for v in verdicts if v.pair.a.attribute == attribute]


def test_v5_story_headings_split_chapters(pack):
    with AnalysisSession(pack, RuleExtractor(), characters=V5_CHARS) as s:
        r = s.add_text("STORY 01\n첫 이야기\n하린은 웃었다.\n\nStory 2. 둘째 이야기\n하린은 걸었다.")
    assert [c.title for c in r.split.chapters if c.title] == ["STORY 01", "Story 2. 둘째 이야기"]


def test_v5_count_contradiction_in_same_story(pack):
    facts, verdicts = _run(pack, "창고에는 낡은 트랙터 한 대뿐이었다.\n\n오후에 하린은 세 대의 트랙터를 차례로 몰았다.",
                           characters=V5_CHARS)
    assert {("트랙터", "1"), ("트랙터", "3")} <= {(f.subject, f.compare_value) for f in facts if f.attribute == "count"}
    found = _contradictions(verdicts, "count")
    assert len(found) == 1 and 0.5 <= found[0].confidence < 0.8          # 바뀔 수 있는 항목 → '중간'


@pytest.mark.parametrize("text", [
    "하린은 커피를 세 잔째 마셨다.",          # 째 → 개수 아님
    "남은 사람은 단 한 명이었다.",            # '단' 은 대상이 아님
    "하린은 사과를 하나씩 나눠 주었다.",
    "손님 두 명이 들어왔다.",                 # 오가는 사람 무리는 세지 않는다
    "직원들은 모두 다섯 명의 손님을 맞았다.",
])
def test_v5_count_ignores(pack, text):
    facts, _ = _run(pack, text, characters=V5_CHARS)
    assert [f for f in facts if f.attribute == "count"] == []


def test_v5_count_change_by_time_cue_or_other_story(pack):
    # 시간이 흐름 → 변화
    _, v = _run(pack, "마당에는 감나무 두 그루가 있었다.\n\n그로부터 다섯 달이 지났다.\n\n마당에는 감나무 네 그루가 있었다.",
                characters=V5_CHARS)
    assert _labels(v, "count") == [VerdictLabel.CHANGE]
    # 변화 표현('남은') → 변화. '늘어선'은 변화 표현이 아니다
    _, v = _run(pack, "농장에는 젖소 세 마리가 있었다.\n\n한 마리를 팔고 남은 젖소 두 마리를 돌봤다.", characters=V5_CHARS)
    assert _labels(v, "count") == [VerdictLabel.CHANGE]
    _, v = _run(pack, "가게에는 화분 진열대 세 대가 있었다.\n\n줄지어 늘어선 네 대의 진열대를 닦았다.", characters=V5_CHARS)
    assert _labels(v, "count") == [VerdictLabel.CONTRADICTION]
    # 다른 이야기(장)끼리는 비교하지 않는다
    _, v = _run(pack, "STORY 1\n창고에는 트랙터 한 대뿐이었다.\n\nSTORY 2\n창고에는 트랙터 세 대가 있었다.",
                characters=V5_CHARS)
    assert _labels(v, "count") == []


def test_v5_fur_color(pack):
    facts, verdicts = _run(pack, "구석에서 하얀 털이 탐스러운 강아지 '두부'가 잠들어 있었다.\n\n"
                                 "하린은 두부의 까만 털을 쓰다듬었다.", characters=V5_CHARS)
    fur = {(f.subject, f.compare_value) for f in facts if f.attribute == "fur_color"}
    assert fur == {("두부", "흰"), ("두부", "검은")}                    # 털 뒤 이름이 대상, 하얀=흰, 까만=검은
    assert len(_contradictions(verdicts, "fur_color")) == 1
    facts, _ = _run(pack, "하린은 그 일을 털어놓았다.", characters=V5_CHARS)
    assert [f for f in facts if f.attribute == "fur_color"] == []


def test_v5_season(pack):
    facts, v = _run(pack, "2월의 첫날이었다. 하린은 길을 나섰다.\n\n그날 오후, 매미가 요란하게 울었다.", characters=V5_CHARS)
    assert {(f.subject, f.compare_value) for f in facts if f.attribute == "season"} == {("(배경)", "겨울"), ("(배경)", "여름")}
    assert len(_contradictions(v, "season")) == 1
    # 사이에 시간이 흐름 → 변화 / 회상 → 변화
    _, v = _run(pack, "2월의 첫날이었다.\n\n일곱 달이 지났다.\n\n매미가 요란하게 울었다.", characters=V5_CHARS)
    assert _labels(v, "season") == [VerdictLabel.CHANGE]
    _, v = _run(pack, "2월의 첫날이었다.\n\n하린은 어린 시절 매미를 잡던 날을 떠올렸다.", characters=V5_CHARS)
    assert _labels(v, "season") == [VerdictLabel.CHANGE]
    # 다른 이야기끼리는 비교하지 않는다
    _, v = _run(pack, "STORY 1\n2월의 첫날이었다.\n\nSTORY 2\n매미가 요란하게 울었다.", characters=V5_CHARS)
    assert _labels(v, "season") == []


@pytest.mark.parametrize("text", [
    "하린은 눈이 좋았다.",                     # 눈동자의 눈
    "꽃잎이 눈처럼 흩날렸다.",
    "하린은 지난 월요일에 왔다.",
])
def test_v5_season_ignores(pack, text):
    facts, _ = _run(pack, text, characters=V5_CHARS)
    assert [f for f in facts if f.attribute == "season"] == []


def test_v5_role_name(pack):
    facts, v = _run(pack, "반장 강태석이 출석을 불렀다.\n\n점심시간에 강태식 반장은 교실을 나갔다.", characters=V5_CHARS)
    assert {(f.subject, f.value) for f in facts if f.attribute == "role_name"} == {("반장", "강태석"), ("반장", "강태식")}
    assert len(_contradictions(v, "role_name")) == 1


@pytest.mark.parametrize("text", [
    "저녁이 되자 선장 강태석이 돌아왔다.",       # '되자' 는 이름이 아님 (강태석 하나뿐)
    "박 선장은 웃었다. 선장 강태석이 말했다.",   # 성만 쓴 말
    "대장 이름은 강태석이었다.",                 # '이름' 은 이름이 아님
    "늙은 선장 강태석이 말했다.",
])
def test_v5_role_name_ignores(pack, text):
    facts, _ = _run(pack, text, characters=V5_CHARS)
    assert {f.value for f in facts if f.attribute == "role_name"} <= {"강태석"}


def test_v5_schema_keys():
    pack = DomainPack.from_dict({**BASE, "attributes": [
        {"id": "season", "label": "계절", "fixed_subject": "(배경)", "qualifier": "chapter",
         "time_varies": True, "change_cues": ["이듬해"], "patterns": ["(?P<value>매미)"]}]})
    a = pack.attribute("season")
    assert (a.fixed_subject, a.qualifier, a.time_varies, a.change_cues) == ("(배경)", "chapter", True, ("이듬해",))
    assert DomainPack.from_dict({**BASE, "attributes": [{"id": "x", "label": "x"}]}).attribute("x").change_cues is None
    for bad in ({"fixed_subject": " "}, {"time_varies": "yes"}, {"change_cues": "이듬해"}):
        with pytest.raises(DomainPackError):
            DomainPack.from_dict({**BASE, "attributes": [{"id": "x", "label": "x", **bad}]})


def test_v5_counter_numbers(pack):
    count = pack.attribute("count")
    assert [normalize_value(v, count, pack) for v in ("세 그루", "한 대", "다섯 마리", "12척")] == ["3", "1", "5", "12"]
