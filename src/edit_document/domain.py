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
QUALIFIER_RULES: frozenset[str] = frozenset({"preceding_word"})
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
    # 측정 대상(qualifier) 찾는 규칙. "preceding_word": 값 바로 앞 단어(조사 제거). None: 사용 안 함.
    # 패턴에 (?P<qualifier>...) 그룹이 있으면 그것이 우선한다.
    qualifier: str | None = None

    def compiled(self) -> list[re.Pattern[str]]:
        return [re.compile(p) for p in self.patterns]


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
        )


# ---------------------------------------------------------------- 내부 검증 도우미

def _parse_attribute(raw: Any, i: int) -> AttributeSpec:
    where = f"attributes[{i}]"
    if not isinstance(raw, Mapping):
        raise DomainPackError(f"{where} 는 매핑이어야 합니다.")
    unknown = set(raw) - {"id", "label", "value_type", "patterns", "change_allowed", "synonyms", "qualifier"}
    if unknown:
        raise DomainPackError(f"{where} 알 수 없는 키: {sorted(unknown)}")
    attr_id = _req_id(raw, "id", where)
    value_type = raw.get("value_type", "text")
    if value_type not in VALUE_TYPES:
        raise DomainPackError(f"{where}.value_type 은 {sorted(VALUE_TYPES)} 중 하나여야 합니다.")
    patterns = tuple(_str_list(raw.get("patterns", []), f"{where}.patterns"))
    for p in patterns:
        rx = _compile(p, f"{where}.patterns")
        if "value" not in rx.groupindex:
            raise DomainPackError(f"{where}.patterns 의 정규식에는 (?P<value>...) 그룹이 있어야 합니다.")
    qualifier = raw.get("qualifier")
    if qualifier is not None and qualifier not in QUALIFIER_RULES:
        raise DomainPackError(f"{where}.qualifier 는 {sorted(QUALIFIER_RULES)} 중 하나여야 합니다.")
    change_allowed = raw.get("change_allowed", False)
    if not isinstance(change_allowed, bool):
        raise DomainPackError(f"{where}.change_allowed 는 true/false 여야 합니다.")
    return AttributeSpec(
        id=attr_id,
        label=_req_str(raw, "label", where),
        value_type=value_type,
        patterns=patterns,
        change_allowed=change_allowed,
        synonyms=_str_map(raw.get("synonyms", {}), f"{where}.synonyms"),
        qualifier=qualifier,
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
