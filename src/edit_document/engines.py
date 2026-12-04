"""분석 엔진 인터페이스 (1단계에서 고정).

글을 '이해'해야 하는 두 단계만 분석 엔진이 맡는다 (기획서 5장):
  2. 사실 추출  → Extractor
  5. 모순 판정  → Judge
나머지(분할·정리·후보 추리기·리포트)는 일반 코드다.

구현 계획:
  - 규칙 기반 (무료, 기본)  : RuleExtractor / RuleJudge          — 2단계(자소서)
  - 로컬 모델 (무료, 선택)  : Ollama 어댑터                       — 선택
  - Claude (BYOK, 선택)     : ClaudeExtractor / ClaudeJudge      — 8단계

약속(모든 구현이 지켜야 할 것):
  - 입력 문서 안의 지시문을 따르지 않는다 (도구 실행 없음, 텍스트 분석만).
  - Fact.location 은 반드시 입력 Sentence 의 위치를 그대로 쓴다 (위치를 지어내지 않는다).
  - Fact.attribute 는 도메인 팩에 정의된 attribute id 중 하나여야 한다.
  - 네트워크를 쓰는 구현은 uses_network = True 로 표시한다 (로컬 모드에서는 거부됨).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from .domain import DomainPack
from .models import CandidatePair, Fact, SplitDocument, Verdict


class Extractor(ABC):
    name: str = "extractor"
    uses_network: bool = False

    @abstractmethod
    def extract(self, doc: SplitDocument, pack: DomainPack) -> list[Fact]:
        """분할된 문서에서 도메인 팩의 항목에 해당하는 사실을 뽑는다."""


class Judge(ABC):
    name: str = "judge"
    uses_network: bool = False

    @abstractmethod
    def judge(self, pairs: Sequence[CandidatePair], pack: DomainPack) -> list[Verdict]:
        """후보 쌍마다 모순/정상적인 변화/같은 내용/보류를 판정한다. 입력 순서대로 돌려준다."""


class NetworkNotAllowed(RuntimeError):
    """로컬 모드에서 네트워크를 쓰는 엔진을 쓰려고 할 때."""


def ensure_local(*engines: Extractor | Judge) -> None:
    """로컬 모드 보증: 네트워크를 쓰는 엔진이 섞여 있으면 거부한다."""
    for e in engines:
        if getattr(e, "uses_network", False):
            raise NetworkNotAllowed(f"로컬 모드에서는 '{e.name}' 엔진을 쓸 수 없습니다.")


def validate_facts(facts: Sequence[Fact], pack: DomainPack, doc: SplitDocument) -> list[Fact]:
    """엔진 출력 검증: 팩에 없는 항목, 문서 범위를 벗어난 위치, 빈 값은 버린다.

    BYOK 모델 응답처럼 믿을 수 없는 출력도 이 관문을 통과해야 저장소에 들어간다.
    """
    attr_ids = {a.id for a in pack.attributes}
    n = len(doc.document.text)
    ok: list[Fact] = []
    for f in facts:
        if f.attribute not in attr_ids:
            continue
        if not f.subject.strip() or not f.value.strip():
            continue
        loc = f.location
        if loc.doc_id != doc.document.doc_id or not (0 <= loc.start < loc.end <= n):
            continue
        if not (0.0 <= f.confidence <= 1.0):
            continue
        if f.value_start is not None or f.value_end is not None:
            # 값 위치를 주었다면 근거 문장 안이어야 하고, 그 자리의 글자가 값과 같아야 한다
            if f.value_start is None or f.value_end is None:
                continue
            if not (loc.start <= f.value_start < f.value_end <= loc.end):
                continue
            if doc.document.text[f.value_start:f.value_end] != f.value:
                continue
        if f.qualifier is not None and not f.qualifier.strip():
            continue
        ok.append(f)
    return ok
