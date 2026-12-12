"""엔진 뼈대: 문서 1개 이상을 받아 6단계를 순서대로 돌린다.

    1. 분할        Splitter
    2. 사실 추출    Extractor (기본 RuleExtractor)
    3. 정리·저장    Normalizer + FactStore
    4. 후보 추리기  FactStore.candidate_pairs (SQL)
    5. 모순 판정    Judge (기본 RuleJudge)
    6. 리포트       report.build_report → JSON
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from .config import DEFAULT_LIMITS, Limits
from typing import Mapping, Sequence

from .characters import NameCounts, apply_characters, count_names, pick_names
from .domain import DomainPack
from .engines import Extractor, Judge, ensure_local, validate_facts
from .log import log_event
from .normalize import Normalizer, resolve_scene_times
from .models import Document, Fact, SplitDocument, Verdict
from .report import build_report
from .config import ALLOWED_EXTENSIONS
from .reader import UnsupportedFormat, document_from_text, read_bytes, read_document
from .splitter import SentenceSplitter, Splitter
from .store import FactStore


REFERENCE_MIN_LINES = 2


def looks_like_reference(text: str, pack: DomainPack) -> bool:
    """설정(기준) 문서처럼 보이는지: 팩의 reference_doc_patterns 에 맞는 줄이 2줄 이상."""
    if not pack.reference_doc_patterns:
        return False
    rx = [re.compile(p) for p in pack.reference_doc_patterns]
    hits = sum(1 for line in text.splitlines() if any(r.search(line) for r in rx))
    return hits >= REFERENCE_MIN_LINES


@dataclass(frozen=True)
class IngestResult:
    doc_id: str
    split: SplitDocument
    facts: list[Fact]


@dataclass(frozen=True)
class AnalysisResult:
    verdicts: list[Verdict]
    report: dict


class AnalysisSession:
    """분석 세션 1회. 여러 문서를 올려 문서 간 비교를 할 수 있다. 끝나면 close()."""

    def __init__(
        self,
        pack: DomainPack,
        extractor: Extractor,
        judge: Judge | None = None,
        *,
        local_only: bool = True,
        sentence_splitter: SentenceSplitter | None = None,
        limits: Limits = DEFAULT_LIMITS,
        characters: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        if judge is None:
            from .rules import RuleJudge
            judge = RuleJudge()
        if local_only:
            ensure_local(extractor, judge)
        self.base_pack = pack
        # 등장인물 (5a): 사용자가 준 목록 + (팩이 원하면) 문서마다 자동으로 찾은 이름
        self.characters: dict[str, tuple[str, ...]] = {k: tuple(v) for k, v in (characters or {}).items()}
        self.pack = apply_characters(pack, self.characters)
        self.extractor = extractor
        self.judge = judge
        self.local_only = local_only
        self.limits = limits
        self.splitter = Splitter(pack.section_patterns, sentence_splitter)
        self.store = FactStore()
        self.normalizer = Normalizer(self.pack)
        self._next = 1
        # 이름 자동 찾기 (v3): 횟수는 문서 전체에서 더한다. 앞 문서를 넣은 뒤 이름이 새로 늘면
        # analyze() 때 모든 문서에서 사실을 다시 뽑는다 (분할 결과는 이 세션 메모리에만 둔다).
        self._name_counts = NameCounts()
        self._splits: list[SplitDocument] = []
        self._stale = False
        # 장면 시각 (소설 v3): 앞 문서의 마지막 장면. 다음 문서 첫머리의 '같은 날 23:00' 을 이것으로 푼다
        self._last_scene: str | None = None
        # 후보 쌍 (4단계) — 사실이 바뀔 때(올리기·다시 뽑기)까지 다시 쓴다. BYOK 는 이것으로 전송 계획을 만든다
        self._pairs: list | None = None

    # ------------------------------------------------------------ 입력

    # reference: 설정(기준) 문서인지. None 이면 팩의 reference_doc_patterns 로 알아본다 (소설 v4).
    # 설정 문서는 올린 순서와 상관없이 읽는 순서의 맨 앞에 둔다 (나이·시간 흐름 비교의 기준).

    def add_file(self, path: str | Path, label: str | None = None,
                 reference: bool | None = None) -> IngestResult:
        doc = read_document(path, self._new_id(), label, self.limits)
        return self._ingest(doc, reference)

    def add_bytes(self, data: bytes, filename: str, label: str | None = None,
                  reference: bool | None = None) -> IngestResult:
        """업로드된 파일 (GUI). 임시 파일을 만들지 않고 메모리에서 바로 읽는다."""
        ext = Path(filename).suffix.lower().lstrip(".")
        if f".{ext}" not in ALLOWED_EXTENSIONS:
            raise UnsupportedFormat("지원하지 않는 형식입니다. TXT, DOCX, PDF 파일만 열 수 있습니다. "
                                    "(HWP는 PDF나 DOCX로 변환해 주세요)")
        doc = read_bytes(data, ext, self._new_id(), label or Path(filename).stem, self.limits)
        return self._ingest(doc, reference)

    def add_text(self, text: str, label: str = "", reference: bool | None = None) -> IngestResult:
        doc = document_from_text(text, self._new_id(), label, self.limits)
        return self._ingest(doc, reference)

    def _learn_names(self, text: str) -> bool:
        """문서 하나의 이름 횟수를 더하고, 새 이름이 생기면 팩을 다시 만든다. 새 이름이 있었는지 돌려준다."""
        self._name_counts.add(count_names(text, self.base_pack))
        known = {n for k, v in self.characters.items() for n in (k, *v)}
        new = [n for n in pick_names(self._name_counts) if n not in known]
        if new:
            for n in new:
                self.characters[n] = ()
            self.pack = apply_characters(self.base_pack, self.characters)
            self.normalizer.pack = self.pack
        log_event("names.detected", new=len(new), total=len(self.characters))
        return bool(new)

    def _new_id(self) -> str:
        doc_id = f"D{self._next}"
        self._next += 1
        return doc_id

    # ------------------------------------------------------------ 1~3단계

    def _ingest(self, doc: Document, reference: bool | None = None) -> IngestResult:
        t0 = time.monotonic()
        if reference is None:
            reference = looks_like_reference(doc.text, self.base_pack)
        new_names = self._learn_names(doc.text) if self.base_pack.name_detection else False
        if new_names and self._splits:
            self._stale = True                                            # 앞 문서도 새 이름으로 다시 뽑는다
        split = self.splitter.split(doc)                                  # 1. 분할
        self.store.add_document(doc, reference=reference)
        saved, dropped = self._extract(split)
        self._splits.append(split)
        self._pairs = None
        log_event("ingest.done", pack=self.pack.id, extractor=self.extractor.name,
                  facts=len(saved), dropped=dropped, reference=reference,
                  ms=int((time.monotonic() - t0) * 1000))
        return IngestResult(doc_id=doc.doc_id, split=split, facts=saved)

    def _extract(self, split: SplitDocument) -> tuple[list[Fact], int]:
        raw = self.extractor.extract(split, self.pack)                    # 2. 사실 추출
        facts = validate_facts(raw, self.pack, split)
        facts = [self.normalizer.apply(f) for f in facts]                 # 3. 정리
        scene_attrs = {a.id for a in self.pack.attributes if a.qualifier == "scene_time"}
        if scene_attrs:
            if split.document.doc_id in self.store.reference_ids():
                # 설정 문서는 장면이 아니다: 앞 장면을 이어 받지도, 다음 문서에 넘기지도 않는다
                facts, _ = resolve_scene_times(facts, scene_attrs, None)
            else:
                facts, self._last_scene = resolve_scene_times(facts, scene_attrs, self._last_scene)
        return self.store.add_facts(facts), len(raw) - len(facts)         # 3. 저장

    def _reextract(self) -> None:
        self.store.delete_facts()
        self._last_scene = None
        for split in self._splits:
            self._extract(split)
        self._stale = False
        self._pairs = None
        log_event("ingest.reextract", documents=len(self._splits))

    def reextract(self) -> None:
        """올린 모든 문서에서 사실을 다시 뽑는다 (BYOK-추출까지: 전송을 확인한 뒤 Claude 로 다시 뽑을 때)."""
        self._reextract()

    # ------------------------------------------------------------ 4~6단계

    def candidates(self) -> list:
        """4단계 후보 쌍 (분석 전에 BYOK 전송 계획을 만들 때도 쓴다). 사실이 그대로면 같은 목록을 돌려준다."""
        if self._stale:
            self._reextract()
        if self._pairs is None:
            self._pairs = list(self.store.candidate_pairs(
                self.pack.timeline_attributes,
                [a.id for a in self.pack.attributes if a.progression]))
        return self._pairs

    def analyze(self) -> AnalysisResult:
        """지금까지 올린 문서 전체(문서 간 비교 포함)에서 모순을 찾는다."""
        t0 = time.monotonic()
        pairs = self.candidates()                                        # 4. 후보 추리기
        verdicts = self.judge.judge(pairs, self.pack) if pairs else []    # 5. 판정
        if len(verdicts) != len(pairs):
            raise RuntimeError("판정 결과 수가 후보 쌍 수와 다릅니다.")
        report = build_report(verdicts, self.store, self.pack,
                              mode="local" if self.local_only else "byok")  # 6. 리포트
        s = report["summary"]
        log_event("analyze.done", pack=self.pack.id, judge=self.judge.name,
                  candidates=len(pairs), contradictions=s["contradictions"],
                  changes=s["changes"], unknown=s["unknown"],
                  ms=int((time.monotonic() - t0) * 1000))
        return AnalysisResult(verdicts=verdicts, report=report)

    # ------------------------------------------------------------ 수명

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "AnalysisSession":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
