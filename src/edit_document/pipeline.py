"""엔진 뼈대: 문서 1개 이상을 받아 6단계를 순서대로 돌린다.

    1. 분할        Splitter                  (이 파일에서 연결 완료)
    2. 사실 추출    Extractor                 (인터페이스 연결 완료, 규칙 구현은 2a)
    3. 정리·저장    normalize + FactStore     (저장 연결 완료, 정규화는 2b)
    4. 후보 추리기  SQL 쿼리                  (2c)
    5. 모순 판정    Judge                     (2c)
    6. 리포트       JSON                      (2c)
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from .config import DEFAULT_LIMITS, Limits
from .domain import DomainPack
from .engines import Extractor, Judge, ensure_local, validate_facts
from .log import log_event
from .models import Document, Fact, SplitDocument
from .reader import document_from_text, read_document
from .splitter import SentenceSplitter, Splitter
from .store import FactStore


@dataclass(frozen=True)
class IngestResult:
    doc_id: str
    split: SplitDocument
    facts: list[Fact]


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
    ) -> None:
        if local_only:
            ensure_local(extractor, *([judge] if judge else []))
        self.pack = pack
        self.extractor = extractor
        self.judge = judge
        self.limits = limits
        self.splitter = Splitter(pack.section_patterns, sentence_splitter)
        self.store = FactStore()
        self._next = 1

    # ------------------------------------------------------------ 입력

    def add_file(self, path: str | Path, label: str | None = None) -> IngestResult:
        doc = read_document(path, self._new_id(), label, self.limits)
        return self._ingest(doc)

    def add_text(self, text: str, label: str = "") -> IngestResult:
        doc = document_from_text(text, self._new_id(), label, self.limits)
        return self._ingest(doc)

    def _new_id(self) -> str:
        doc_id = f"D{self._next}"
        self._next += 1
        return doc_id

    # ------------------------------------------------------------ 1~3단계

    def _ingest(self, doc: Document) -> IngestResult:
        t0 = time.monotonic()
        split = self.splitter.split(doc)                                  # 1. 분할
        raw = self.extractor.extract(split, self.pack)                    # 2. 사실 추출
        facts = validate_facts(raw, self.pack, split)
        facts = [self._tidy(f) for f in facts]                            # 3. 정리 (2b 에서 확장)
        self.store.add_document(doc)
        saved = self.store.add_facts(facts)                               # 3. 저장
        log_event("ingest.done", pack=self.pack.id, extractor=self.extractor.name,
                  facts=len(saved), dropped=len(raw) - len(facts),
                  ms=int((time.monotonic() - t0) * 1000))
        return IngestResult(doc_id=doc.doc_id, split=split, facts=saved)

    def _tidy(self, f: Fact) -> Fact:
        """최소 정리: 대상 별칭 통합. 값 정규화(석 달 → 3개월)는 2b 단계."""
        from dataclasses import replace
        canonical = self.pack.canonical_subject(f.subject)
        return f if canonical == f.subject else replace(f, subject=canonical)

    # ------------------------------------------------------------ 수명

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "AnalysisSession":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
