"""도메인 팩 스키마 (1단계에서 고정 — 이후 단계는 이 구조에 맞춰 YAML 을 작성한다).

도메인 팩 = 문서 종류별로 달라지는 부분만 모은 설정:
  무엇을 추출할지(attributes), 표기 통합(synonyms, aliases), 장/항목 제목 패턴, 안내 문구.

YAML 예시 (2a 단계에서 packs/resume.yaml 로 작성):

    id: resume
    name: 자소서·이력서
    version: 1
    section_patterns:
      - '\\d+\\.\\s*.{1,30}'           # "1. 지원 동기"
    attributes:
      - id: period
        label: 기간
        value_type: duration
        change_allowed: false
        patterns:
          - '(?P<value>\\d+\\s*개월)'
    synonyms:
      석 달: 3개월
    aliases:
      프로젝트 A: [A 프로젝트, 에이 프로젝트]
    subject_patterns:                  # 대상 이름을 찾는 정규식 ((?P<subject>...) 필수)
      - "'(?P<subject>[^']{2,30})'\\s*프로젝트"
    default_subject: 지원자            # 대상을 못 찾았을 때
    subject_scope: chapter             # 언급된 대상이 이어지는 범위: sentence|paragraph|chapter|document
    change_cues: [연장, 변경, 목표]     # 이 말이 근거 문장에 있으면 '정상적인 변화' 후보
    notices: []

소설 팩(5단계)에서 추가된 선택 키:

    name_detection: true               # 문서에서 등장인물 이름을 자동으로 찾는다 (characters.py)
    pronouns: [그, 그녀, 그들]          # 이름 후보에서 뺄 말
    flashback_cues: [회상, 어린 시절]   # 근거 문장·장 제목에 있으면 과거 장면일 수 있음
    scene_time_patterns:               # 장면 날짜 ((?P<time>...) 필수). qualifier: scene_time 이 쓴다
      - '(?P<time>\\d{1,2}월\\s?\\d{1,2}일)'
      # v3: 선택 그룹 day·part·clock 이 있으면 '날짜 + 시각(없으면 때)' 로 맞춘다 ('5월 2일 밤 22:00' = '5월 2일 22:00').
      #     same_day('같은 날')·same_clock('같은 시각') 그룹은 앞 장면(앞 문서 포함)의 날짜·시각을 이어 받는다.
    scene_place_patterns:              # v3: 장면 머리말 '5월 2일 22:00, 서쪽 방파제.' 의 장소 ((?P<place>...) 필수)
      - '^\\s?,\\s?(?P<place>[가-힣 ]{2,20}?)\\s?\\.?$'   # 날짜 뒤 나머지 글에 맞춘다. 장면에 나오는 인물마다 위치 사실을 만든다
    attributes:
      - id: time_jump
        timeline: true                 # 비교하지 않고, 다른 쌍의 '사이에 흐른 시간'으로만 쓴다
      - id: age
        progression: increasing        # 읽는 순서대로 늘어나야 정상 (흐른 시간과 맞는지 확인)
      - id: status
        terminal_value: 사망           # 이 값 뒤에 다른 값(활동)이 나오면 모순 (회상 제외)
      - id: location
        qualifier: scene_time          # 측정 대상 = 그 장면의 날짜. 날짜를 모르면 버린다

소설 팩 v5 에서 추가된 항목 선택 키:

    attributes:
      - id: season
        fixed_subject: (배경)          # 대상이 인물이 아닌 항목: 모든 값을 이 대상으로 모은다
        qualifier: chapter             # 같은 장(이야기) 안에서만 비교한다. 장 제목이 없으면 문서 전체
        time_varies: true              # 사이에 시간 흐름(timeline)이 있거나 회상이면 '변화'
        change_cues: [이듬해]          # 이 항목만의 변화 표현 (있으면 팩의 change_cues 대신 쓴다)

패턴 안의 '{NAME}' 은 세션의 등장인물 이름 목록(정규식 대안)으로 바뀐다 (characters.apply_characters).
이름을 모르면 그 패턴은 아무것도 찾지 않는다.

2a 단계의 로더는 yaml.safe_load() 결과를 DomainPack.from_dict() 에 넘기기만 하면 된다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

SCHEMA_VERSION = 1

VALUE_TYPES: frozenset[str] = frozenset(
    {"text", "number", "percent", "duration", "date", "money", "quantity"}
)
SUBJECT_SCOPES: frozenset[str] = frozenset({"sentence", "paragraph", "chapter", "document"})
QUALIFIER_RULES: frozenset[str] = frozenset({"preceding_word", "scene_time", "chapter"})
PROGRESSIONS: frozenset[str] = frozenset({"increasing"})
NAME_PLACEHOLDER = "{NAME}"
NO_MATCH = "(?!)"           # 이름을 모를 때 {NAME} 자리에 넣는 '아무것도 못 찾는' 정규식
_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class DomainPackError(ValueError):
    """도메인 팩 설정이 스키마에 맞지 않을 때."""


@dataclass(frozen=True)
class AttributeSpec:
    """추출 항목 1개 (예: 눈 색, 프로젝트 기간, 계약 금액)."""

    id: str
    label: str
    value_type: str = "text"
    # 정규식 목록. 이름 있는 그룹 (?P<value>...) 필수, (?P<subject>...) 선택.
    patterns: tuple[str, ...] = ()
    # True 면 값이 바뀌어도 '정상적인 변화'일 수 있음 (예: 직업, 머리색) → 판정 단계에서 맥락 확인
    change_allowed: bool = False
    # 값 표기 통합 사전 (이 항목에만 적용). 예: {"벽안": "푸른 눈"}
    synonyms: Mapping[str, str] = field(default_factory=dict)
    # 측정 대상(qualifier) 찾는 규칙. "preceding_word": 값 바로 앞 단어(조사 제거).
    #   "scene_time": 장면 날짜. "chapter": 장 제목 (같은 장끼리만 비교, 소설 v5). None: 사용 안 함.
    # 패턴에 (?P<qualifier>...) 그룹이 있으면 그것이 우선한다.
    qualifier: str | None = None
    # True 면 비교 대상이 아니라 시간 흐름 표시 (예: "3년 후") — 다른 쌍의 판정 근거로만 쓴다.
    timeline: bool = False
    # 이 값이 나온 뒤에 다른 값이 나오면 모순 (예: 사망 뒤 등장). 회상 표현이 있으면 예외.
    terminal_value: str | None = None
    # "increasing": 읽는 순서대로 늘어나야 정상 (예: 나이). 흐른 시간(timeline)과 맞는지 본다.
    progression: str | None = None
    # ---- 소설 v5 선택 키
    # 대상이 인물이 아닌 항목 (예: 계절 → '(배경)'). 값 패턴의 subject 그룹·문장 속 인물보다 우선한다.
    fixed_subject: str | None = None
    # True 면 두 값 사이에 시간 흐름(timeline) 사실이 있거나 회상 장면일 때 '변화'로 본다 (예: 계절, 개수).
    time_varies: bool = False
    # 이 항목만의 변화 표현. None 이면 팩의 change_cues 를 쓴다 ([] 면 변화 표현 없음).
    change_cues: tuple[str, ...] | None = None

    def compiled(self) -> list[re.Pattern[str]]:
        return [re.compile(p.replace(NAME_PLACEHOLDER, NO_MATCH)) for p in self.patterns]


@dataclass(frozen=True)
class DomainPack:
    id: str
    name: str
    version: int
    attributes: tuple[AttributeSpec, ...]
    description: str = ""
    section_patterns: tuple[str, ...] = ()
    synonyms: Mapping[str, str] = field(default_factory=dict)       # 전체 공통 값 표기 통합
    aliases: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # 대상 이름 통합
    notices: tuple[str, ...] = ()                                   # 화면 안내 문구
    subject_patterns: tuple[str, ...] = ()       # (?P<subject>...) 가 있는 정규식
    default_subject: str = ""                    # 대상을 못 찾았을 때 쓸 이름 ("" = 그 사실은 버림)
    subject_scope: str = "chapter"               # 언급된 대상이 이어지는 범위
    change_cues: tuple[str, ...] = ()            # 변화 표현 (판정 단계에서 사용)
    # ---- 5단계 (소설) 선택 키
    name_detection: bool = False                 # 등장인물 이름 자동 찾기
    pronouns: tuple[str, ...] = ()               # 이름 후보에서 뺄 대명사
    flashback_cues: tuple[str, ...] = ()         # 회상·과거 장면 표현
    scene_time_patterns: tuple[str, ...] = ()    # 장면 날짜 정규식 ((?P<time>...))
    scene_place_patterns: tuple[str, ...] = ()   # 장면 머리말의 장소 정규식 ((?P<place>...)), 소설 v3
    reference_doc_patterns: tuple[str, ...] = () # 설정(기준) 문서의 줄 모양 (줄 단위 정규식), 소설 v4

    @property
    def timeline_attributes(self) -> tuple[str, ...]:
        return tuple(a.id for a in self.attributes if a.timeline)

    # ------------------------------------------------------------ 조회

    def attribute(self, attr_id: str) -> AttributeSpec:
        for a in self.attributes:
            if a.id == attr_id:
                return a
        raise KeyError(attr_id)

    def canonical_subject(self, name: str) -> str:
        """별칭 → 대표 이름. 사전에 없으면 그대로."""
        name = name.strip()
        for canonical, alts in self.aliases.items():
            if name == canonical or name in alts:
                return canonical
        return name

    # ------------------------------------------------------------ 생성·검증

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DomainPack":
        if not isinstance(data, Mapping):
            raise DomainPackError("도메인 팩 최상위는 매핑(키: 값)이어야 합니다.")
        unknown = set(data) - {
            "id", "name", "version", "description", "section_patterns",
            "attributes", "synonyms", "aliases", "notices", "schema",
            "subject_patterns", "default_subject", "subject_scope", "change_cues",
            "name_detection", "pronouns", "flashback_cues", "scene_time_patterns",
            "scene_place_patterns", "reference_doc_patterns",
        }
        if unknown:
            raise DomainPackError(f"알 수 없는 키: {sorted(unknown)}")
        if data.get("schema", SCHEMA_VERSION) != SCHEMA_VERSION:
            raise DomainPackError(f"지원하지 않는 스키마 버전: {data.get('schema')}")

        pack_id = _req_id(data, "id")
        name = _req_str(data, "name")
        version = data.get("version", 1)
        if not isinstance(version, int) or version < 1:
            raise DomainPackError("version 은 1 이상의 정수여야 합니다.")

        raw_attrs = data.get("attributes")
        if not isinstance(raw_attrs, list) or not raw_attrs:
            raise DomainPackError("attributes 는 1개 이상인 목록이어야 합니다.")
        attrs = tuple(_parse_attribute(a, i) for i, a in enumerate(raw_attrs))
        ids = [a.id for a in attrs]
        dup = {x for x in ids if ids.count(x) > 1}
        if dup:
            raise DomainPackError(f"attribute id 중복: {sorted(dup)}")

        section_patterns = tuple(_str_list(data.get("section_patterns", []), "section_patterns"))
        for p in section_patterns:
            _compile(p, "section_patterns")

        aliases_raw = data.get("aliases", {}) or {}
        if not isinstance(aliases_raw, Mapping):
            raise DomainPackError("aliases 는 매핑이어야 합니다.")
        aliases = {str(k): tuple(_str_list(v, f"aliases.{k}")) for k, v in aliases_raw.items()}

        subject_patterns = tuple(_str_list(data.get("subject_patterns", []), "subject_patterns"))
        for p in subject_patterns:
            if "subject" not in _compile(p, "subject_patterns").groupindex:
                raise DomainPackError("subject_patterns 의 정규식에는 (?P<subject>...) 그룹이 있어야 합니다.")
        subject_scope = data.get("subject_scope", "chapter")
        if subject_scope not in SUBJECT_SCOPES:
            raise DomainPackError(f"subject_scope 는 {sorted(SUBJECT_SCOPES)} 중 하나여야 합니다.")
        scene_time_patterns = tuple(_str_list(data.get("scene_time_patterns", []), "scene_time_patterns"))
        for p in scene_time_patterns:
            if "time" not in _compile(p, "scene_time_patterns").groupindex:
                raise DomainPackError("scene_time_patterns 의 정규식에는 (?P<time>...) 그룹이 있어야 합니다.")
        if any(a.qualifier == "scene_time" for a in attrs) and not scene_time_patterns:
            raise DomainPackError("qualifier: scene_time 을 쓰려면 scene_time_patterns 가 필요합니다.")
        scene_place_patterns = tuple(_str_list(data.get("scene_place_patterns", []), "scene_place_patterns"))
        for p in scene_place_patterns:
            if "place" not in _compile(p, "scene_place_patterns").groupindex:
                raise DomainPackError("scene_place_patterns 의 정규식에는 (?P<place>...) 그룹이 있어야 합니다.")
        reference_doc_patterns = tuple(_str_list(data.get("reference_doc_patterns", []), "reference_doc_patterns"))
        for p in reference_doc_patterns:
            _compile(p, "reference_doc_patterns")
        if scene_place_patterns and not any(a.qualifier == "scene_time" for a in attrs):
            raise DomainPackError("scene_place_patterns 를 쓰려면 qualifier: scene_time 인 항목이 필요합니다.")
        name_detection = data.get("name_detection", False)
        if not isinstance(name_detection, bool):
            raise DomainPackError("name_detection 은 true/false 여야 합니다.")
        default_subject = data.get("default_subject", "") or ""
        if not isinstance(default_subject, str):
            raise DomainPackError("default_subject 는 문자열이어야 합니다.")

        return cls(
            id=pack_id,
            name=name,
            version=version,
            attributes=attrs,
            description=str(data.get("description", "")),
            section_patterns=section_patterns,
            synonyms=_str_map(data.get("synonyms", {}), "synonyms"),
            aliases=aliases,
            notices=tuple(_str_list(data.get("notices", []), "notices")),
            subject_patterns=subject_patterns,
            default_subject=default_subject.strip(),
            subject_scope=subject_scope,
            change_cues=tuple(_str_list(data.get("change_cues", []), "change_cues")),
            name_detection=name_detection,
            pronouns=tuple(_str_list(data.get("pronouns", []), "pronouns")),
            flashback_cues=tuple(_str_list(data.get("flashback_cues", []), "flashback_cues")),
            scene_time_patterns=scene_time_patterns,
            scene_place_patterns=scene_place_patterns,
            reference_doc_patterns=reference_doc_patterns,
        )


# ---------------------------------------------------------------- 내부 검증 도우미

def _parse_attribute(raw: Any, i: int) -> AttributeSpec:
    where = f"attributes[{i}]"
    if not isinstance(raw, Mapping):
        raise DomainPackError(f"{where} 는 매핑이어야 합니다.")
    unknown = set(raw) - {"id", "label", "value_type", "patterns", "change_allowed", "synonyms", "qualifier",
                          "timeline", "terminal_value", "progression", "fixed_subject", "time_varies",
                          "change_cues"}
    if unknown:
        raise DomainPackError(f"{where} 알 수 없는 키: {sorted(unknown)}")
    attr_id = _req_id(raw, "id", where)
    value_type = raw.get("value_type", "text")
    if value_type not in VALUE_TYPES:
        raise DomainPackError(f"{where}.value_type 은 {sorted(VALUE_TYPES)} 중 하나여야 합니다.")
    patterns = tuple(_str_list(raw.get("patterns", []), f"{where}.patterns"))
    for p in patterns:
        rx = _compile(p.replace(NAME_PLACEHOLDER, NO_MATCH), f"{where}.patterns")
        if "value" not in rx.groupindex:
            raise DomainPackError(f"{where}.patterns 의 정규식에는 (?P<value>...) 그룹이 있어야 합니다.")
    qualifier = raw.get("qualifier")
    if qualifier is not None and qualifier not in QUALIFIER_RULES:
        raise DomainPackError(f"{where}.qualifier 는 {sorted(QUALIFIER_RULES)} 중 하나여야 합니다.")
    change_allowed = raw.get("change_allowed", False)
    if not isinstance(change_allowed, bool):
        raise DomainPackError(f"{where}.change_allowed 는 true/false 여야 합니다.")
    timeline = raw.get("timeline", False)
    if not isinstance(timeline, bool):
        raise DomainPackError(f"{where}.timeline 은 true/false 여야 합니다.")
    if timeline and value_type != "duration":
        raise DomainPackError(f"{where}.timeline 항목의 value_type 은 duration 이어야 합니다.")
    terminal_value = raw.get("terminal_value")
    if terminal_value is not None and (not isinstance(terminal_value, str) or not terminal_value.strip()):
        raise DomainPackError(f"{where}.terminal_value 는 비어 있지 않은 문자열이어야 합니다.")
    progression = raw.get("progression")
    if progression is not None:
        if progression not in PROGRESSIONS:
            raise DomainPackError(f"{where}.progression 은 {sorted(PROGRESSIONS)} 중 하나여야 합니다.")
        if value_type not in ("number", "quantity"):
            raise DomainPackError(f"{where}.progression 은 숫자 항목에만 쓸 수 있습니다.")
    fixed_subject = raw.get("fixed_subject")
    if fixed_subject is not None and (not isinstance(fixed_subject, str) or not fixed_subject.strip()):
        raise DomainPackError(f"{where}.fixed_subject 는 비어 있지 않은 문자열이어야 합니다.")
    time_varies = raw.get("time_varies", False)
    if not isinstance(time_varies, bool):
        raise DomainPackError(f"{where}.time_varies 는 true/false 여야 합니다.")
    change_cues = raw.get("change_cues")
    if change_cues is not None:
        change_cues = tuple(_str_list(change_cues, f"{where}.change_cues"))
    return AttributeSpec(
        id=attr_id,
        label=_req_str(raw, "label", where),
        value_type=value_type,
        patterns=patterns,
        change_allowed=change_allowed,
        synonyms=_str_map(raw.get("synonyms", {}), f"{where}.synonyms"),
        qualifier=qualifier,
        timeline=timeline,
        terminal_value=terminal_value.strip() if terminal_value else None,
        progression=progression,
        fixed_subject=fixed_subject.strip() if fixed_subject else None,
        time_varies=time_varies,
        change_cues=change_cues,
    )


def _req_str(d: Mapping[str, Any], key: str, where: str = "") -> str:
    v = d.get(key)
    if not isinstance(v, str) or not v.strip():
        raise DomainPackError(f"{where + '.' if where else ''}{key} 는 비어 있지 않은 문자열이어야 합니다.")
    return v.strip()


def _req_id(d: Mapping[str, Any], key: str, where: str = "") -> str:
    v = _req_str(d, key, where)
    if not _ID.match(v):
        raise DomainPackError(
            f"{where + '.' if where else ''}{key} 는 영문 소문자로 시작하는 소문자·숫자·_ 조합이어야 합니다."
        )
    return v


def _str_list(v: Any, where: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise DomainPackError(f"{where} 는 문자열 목록이어야 합니다.")
    return list(v)


def _str_map(v: Any, where: str) -> dict[str, str]:
    if v is None:
        return {}
    if not isinstance(v, Mapping):
        raise DomainPackError(f"{where} 는 매핑이어야 합니다.")
    return {str(k): str(val) for k, val in v.items()}


def _compile(p: str, where: str) -> re.Pattern[str]:
    try:
        return re.compile(p)
    except re.error as e:
        raise DomainPackError(f"{where} 정규식 오류: {e}") from e
