"""등장인물 이름 (5a, 소설 도메인).

소설은 작품마다 인물이 달라서 팩(YAML)에 이름을 적어 둘 수 없다. 이름은 두 곳에서 온다:
  1. 사용자가 세션에 준 목록   {"김민수": ["민수", "민수 씨"]}  (대표 이름: 별칭들)
  2. 자동 찾기 (팩 name_detection: true) — Kiwi 품사 태그 NNP(고유명사) 중
     '사람처럼 쓰인' 것: 은/는/이/가/에게/씨/와/과/의 가 붙은 횟수가 2번 이상이고,
     장소처럼(에/에서/으로/로) 쓰인 횟수보다 많을 때. 횟수는 세션의 문서 전체에서 더한다.
     v3 보조 규칙: Kiwi 가 한 글자씩 쪼개는 2~3글자 낱말(사전에 없는 이름: 서/윤, 이/안)에
     사람 조사가 2번 이상 붙으면 이름으로 본다. 설정 목록의 "인물: 하람" 은 한 번이라도 이름으로 본다.

apply_characters() 는 이름으로 팩을 보강한 새 팩을 만든다 (원래 팩은 그대로):
  - subject_patterns 에 이름 찾기 정규식 추가
  - aliases 에 별칭 추가
  - 값 패턴 안의 '{NAME}' 을 이름 목록으로 바꿈
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from .domain import NAME_PLACEHOLDER, AttributeSpec, DomainPack

_PERSON_PARTICLES = ("은", "는", "이", "가", "에게", "께", "씨", "와", "과", "의", "을", "를", "아", "야")
_PLACE_PARTICLES = ("에", "에서", "으로", "로")
_ACTOR_PARTICLES = ("은", "는", "이", "가", "에게", "께", "와", "과", "아", "야")
_HANGUL_NAME = re.compile(r"^[가-힣]{2,4}$")
# 이름 바로 뒤에 올 수 있는 것 (조사·호칭·문장부호·공백). 이름이 더 긴 낱말의 일부가 아니게 한다.
_NAME_END = r"(?=씨|님|[은는이가의을를와과도에야아랑만께]|\s|[,.!?…\"'”’)]|$)"

MIN_PERSON_USES = 2

# 보조 규칙: 2~3글자 + 사람 조사 ("서윤은", "이안이")
_UNKNOWN_NAME = re.compile("(?<![가-힣])([가-힣]{2,3})(은|는|이|가|에게|와|과|의)(?![가-힣])")
# 설정 목록: "인물: 하람" / "등장인물 : 도겸" (한 줄 전체)
_LISTED_NAME = re.compile(r"^[ \t]*(?:인물|등장인물|이름)[ \t]?:[ \t]?([가-힣]{2,4})[ \t]*$", re.MULTILINE)

_kiwi = None
_lock = threading.Lock()


def _get_kiwi():
    global _kiwi
    with _lock:
        if _kiwi is None:
            from kiwipiepy import Kiwi
            _kiwi = Kiwi()
        return _kiwi


@dataclass
class NameCounts:
    """이름 후보별 쓰임 횟수. 세션은 문서마다 더해 가며 쓴다 (한 문서에 한 번만 나와도 합쳐서 찾는다)."""
    person: Counter = field(default_factory=Counter)
    place: Counter = field(default_factory=Counter)
    listed: Counter = field(default_factory=Counter)      # 설정 목록 "인물: 하람"
    actor: Counter = field(default_factory=Counter)       # 그중 은/는/이/가/에게/씨/와/과 (주어·상대로 쓰임)

    def add(self, other: "NameCounts") -> None:
        self.person.update(other.person)
        self.place.update(other.place)
        self.listed.update(other.listed)
        self.actor.update(other.actor)


def count_names(text: str, pack: DomainPack) -> NameCounts:
    """문서 하나의 이름 후보 횟수 (Kiwi 고유명사 + 보조 규칙 + 설정 목록)."""
    counts = NameCounts()
    stop = set(pack.pronouns)
    tokens = _get_kiwi().tokenize(text)
    for i, t in enumerate(tokens):
        if t.tag != "NNP" or not _HANGUL_NAME.match(t.form) or t.form in stop:
            continue
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        gap = (nxt.start - (t.start + t.len)) if nxt is not None else -1
        if nxt is not None and nxt.form in ("씨", "님") and gap in (0, 1):     # "민수 씨"
            counts.person[t.form] += 1
            counts.actor[t.form] += 1
            continue
        if gap != 0:                                          # 뒤에 바로 붙은 말이 없음
            if len(t.form) >= 3 and t.form.endswith("이"):    # "지은이" (이름 + 접사 '이')
                counts.person[t.form[:-1]] += 1
                counts.actor[t.form[:-1]] += 1
            continue
        if nxt.form in _PLACE_PARTICLES and nxt.tag.startswith("J"):
            counts.place[t.form] += 1
        elif nxt.form in _PERSON_PARTICLES and (nxt.tag.startswith("J") or nxt.tag in ("NNB", "XSN")):
            counts.person[t.form] += 1
            if nxt.form in _ACTOR_PARTICLES:
                counts.actor[t.form] += 1

    # v3 보조 규칙: Kiwi 사전에 없어 한 글자씩 쪼개지는 이름 ("서윤은" → 서/윤/은, "이안이" → 이/안/이)
    unknown: dict[str, list[str]] = {}
    for m in _UNKNOWN_NAME.finditer(text):
        unknown.setdefault(m.group(1), []).append(m.group(2))
    for word, particles in unknown.items():
        if word in stop:
            continue
        if _split_into_syllables(word, "") or any(_split_into_syllables(word, p) for p in set(particles)):
            # Kiwi 가 몇 번은 고유명사로 읽었을 수 있다: 같은 쓰임을 두 번 세지 않게 큰 쪽을 쓴다
            counts.person[word] = max(counts.person[word], len(particles))
            counts.actor[word] = max(counts.actor[word], sum(p in _ACTOR_PARTICLES for p in particles))

    for m in _LISTED_NAME.finditer(text):
        if m.group(1) not in stop:
            counts.listed[m.group(1)] += 1
    return counts


def pick_names(counts: NameCounts, min_uses: int = MIN_PERSON_USES) -> list[str]:
    """사람처럼 쓰인 횟수가 min_uses 이상이고 장소처럼 쓰인 횟수보다 많은 이름 + 설정 목록의 이름.
    v3: '의·을·를' 로만 쓰인 말("유리해협의 기록")은 빼고, 주어·상대로 한 번 이상 쓰인 것만."""
    names = [n for n, c in counts.person.most_common()
             if c >= min_uses and c > counts.place[n] and counts.actor[n] >= 1]
    names += [n for n in counts.listed if n not in names]
    return names


def detect_names(text: str, pack: DomainPack, min_uses: int = MIN_PERSON_USES) -> list[str]:
    """문서에서 등장인물로 보이는 이름 후보 (많이 나온 순, 설정 목록의 이름은 뒤에)."""
    return pick_names(count_names(text, pack), min_uses)


def _split_into_syllables(word: str, particle: str) -> bool:
    toks = [t for t in _get_kiwi().tokenize(word + particle) if t.start < len(word)]
    return (len(toks) >= 2 and all(t.len == 1 for t in toks)
            and toks[-1].start + toks[-1].len == len(word))


def parse_character_lines(text: str) -> dict[str, tuple[str, ...]]:
    """GUI 입력: 한 줄에 한 인물, 쉼표로 별칭. '김민수, 민수, 민수 씨' → {'김민수': ('민수', '민수 씨')}"""
    book: dict[str, tuple[str, ...]] = {}
    for line in text.splitlines():
        names = [" ".join(x.split()) for x in line.split(",")]
        names = [n for n in names if n]
        if names:
            book[names[0]] = tuple(dict.fromkeys(names[1:]))
    return book


def apply_characters(pack: DomainPack, characters: Mapping[str, Sequence[str]]) -> DomainPack:
    """이름 목록으로 보강한 팩. 이름이 없으면 원래 팩을 그대로 돌려준다."""
    book = {k.strip(): tuple(a.strip() for a in v if a.strip()) for k, v in characters.items() if k.strip()}
    if not book:
        return pack
    all_names = {n for k, v in book.items() for n in (k, *v)}
    alternation = "|".join(re.escape(n) for n in sorted(all_names, key=len, reverse=True))
    name_rx = rf"(?<![가-힣A-Za-z])(?:{alternation}){_NAME_END}"
    subject_rx = rf"(?<![가-힣A-Za-z])(?P<subject>{alternation}){_NAME_END}"

    aliases = {k: tuple(v) for k, v in pack.aliases.items()}
    for canonical, alts in book.items():
        aliases[canonical] = tuple(dict.fromkeys((*aliases.get(canonical, ()), *alts)))

    def fill(a: AttributeSpec) -> AttributeSpec:
        if not any(NAME_PLACEHOLDER in p for p in a.patterns):
            return a
        return replace(a, patterns=tuple(p.replace(NAME_PLACEHOLDER, name_rx) for p in a.patterns))

    return replace(
        pack,
        subject_patterns=(*pack.subject_patterns, subject_rx),
        aliases=aliases,
        attributes=tuple(fill(a) for a in pack.attributes),
    )
