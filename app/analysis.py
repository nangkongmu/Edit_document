"""화면에서 쓰는 분석 실행 (Qt 없음 — 작업 스레드와 설치 확인 모드가 함께 쓴다). 8단계 BYOK 단계 실행 포함.

엔진 API(AnalysisSession·report)만 쓴다. 결과는 메모리에만 두고 파일로 저장하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from edit_document.characters import parse_character_lines
from edit_document.models import confidence_band
from edit_document.packs import builtin_pack
from edit_document.pipeline import AnalysisSession
from edit_document.reader import DocumentError
from edit_document.rules import RuleExtractor

BAND_TEXT = {"high": "높음", "medium": "중간", "low": "낮음(확인 필요)"}
REFERENCE_MARK = " (설정)"


@dataclass
class AnalysisOutput:
    report: dict[str, Any]
    facts: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)        # 화면에만 보여 준다 (로그에 넣지 않음)
    byok: dict[str, Any] | None = None                     # BYOK 결과 요약 (개수·토큰·오류 종류만)


def run_analysis(pack_id: str, files: Sequence[tuple[str, Path | bytes]], characters: str = "") -> AnalysisOutput:
    """무료 로컬 모드. files: (표시 이름, 경로 또는 바이트). 읽지 못한 파일은 errors 에 넣고 나머지로 분석한다."""
    pack = builtin_pack(pack_id)
    with AnalysisSession(pack, RuleExtractor(), characters=parse_character_lines(characters)) as s:
        errors = _ingest(s, files)
        return _output(s, pack, s.analyze(), errors)
    # 세션 DB(메모리)는 여기서 닫힌다. 화면에 필요한 결과만 남긴다.


def _ingest(s: AnalysisSession, files: Sequence[tuple[str, Path | bytes]]) -> list[str]:
    errors: list[str] = []
    for shown, src in files:
        try:
            if isinstance(src, bytes):
                s.add_bytes(src, shown)
            else:
                s.add_file(src, label=Path(shown).stem)
        except DocumentError as e:
            errors.append(f"{shown}: {e}")
    return errors


def _output(s: AnalysisSession, pack: Any, result: Any, errors: list[str], byok: dict | None = None) -> AnalysisOutput:
    refs = s.store.reference_ids()
    labels = {d: l + (REFERENCE_MARK if d in refs else "") for d, l, _ in s.store.documents()}
    seq = s.store.reading_order()          # 설정 문서가 먼저 (소설 v4)
    facts = [{
        "subject": f.subject,
        "attribute": f.attribute,
        "attribute_label": pack.attribute(f.attribute).label,
        "qualifier": f.qualifier or "",
        "value": f.value,
        "compare_value": f.compare_value,
        "where": f.location.describe(labels.get(f.location.doc_id)),
        "line": f.location.line,
        "seq": seq.get(f.location.doc_id, 0),
        "band": BAND_TEXT[confidence_band(f.confidence).value],
        "evidence": f.evidence,
    } for f in s.store.facts()]
    return AnalysisOutput(report=result.report, facts=facts, errors=errors, byok=byok)


# ---------------------------------------------------------------- BYOK (8단계)

BYOK_MODES = {"judge": "BYOK-판정만", "extract": "BYOK-추출까지"}


class ByokRun:
    """BYOK 분석 한 번. 화면이 작업 스레드에서 단계별로 부르고, 단계 사이에 전송 확인을 받는다.

        plan = run.prepare()               문서 읽기·분할 (+ 규칙 추출). 네트워크 없음. 첫 전송 계획 (없으면 None)
        [확인] plan.kind == "extract"  →  plan = run.send_extraction(plan)   Claude 로 다시 추출 → 판정 계획
        [확인] plan.kind == "judge"    →  out = run.finish(plan)              Claude 판정 → 리포트
        run.close()                        세션·클라이언트 닫기 (취소했을 때도)

    확인하지 않은 계획은 엔진이 보내지 않는다 (SendNotApproved). 키는 보낼 때 client_factory 안에서만 꺼낸다.
    """

    def __init__(self, pack_id: str, files: Sequence[tuple[str, Path | bytes]], characters: str, mode: str,
                 client_factory: Callable[[], Any]) -> None:
        from edit_document.claude import ClaudeExtractor, ClaudeJudge

        if mode not in BYOK_MODES:
            raise ValueError(mode)
        self.mode = mode
        self.files = list(files)
        self.pack = builtin_pack(pack_id)
        self._factory = client_factory
        self._client: Any = None
        self.judge = ClaudeJudge(self._shared_client)
        self.extractor = ClaudeExtractor(self._shared_client) if mode == "extract" else None
        self.session = AnalysisSession(self.pack, self.extractor or RuleExtractor(), self.judge, local_only=False,
                                       characters=parse_character_lines(characters))
        self.errors: list[str] = []

    def _shared_client(self) -> Any:
        if self._client is None:
            self._client = self._factory()
        return self._client

    def prepare(self) -> Any:
        if self.extractor is not None:
            self.extractor.collecting = True
        try:
            self.errors = _ingest(self.session, self.files)
        finally:
            if self.extractor is not None:
                self.extractor.collecting = False
        if self.extractor is not None:
            plan = self.extractor.pending_plan()
            if plan.requests:
                return plan
        return self.judge_plan()

    def judge_plan(self) -> Any:
        pairs = self.session.candidates()
        return self.judge.plan(pairs, self.session.pack) if pairs else None

    def send_extraction(self, plan: Any) -> Any:
        assert self.extractor is not None
        self.extractor.approve(plan)
        self.session.reextract()
        return self.judge_plan()

    def finish(self, plan: Any | None) -> AnalysisOutput:
        if plan is not None:
            self.judge.approve(plan)
        result = self.session.analyze()
        return _output(self.session, self.pack, result, self.errors, self.summary())

    def summary(self) -> dict[str, Any]:
        """화면에 보여 줄 BYOK 결과 (개수·토큰·오류 종류만)."""
        from edit_document.claude import PRICES_PER_MTOK

        engines = [e for e in (self.extractor, self.judge) if e is not None]
        inp = sum(e.stats.input_tokens for e in engines)
        out = sum(e.stats.output_tokens for e in engines)
        price = PRICES_PER_MTOK.get(self.judge.model)
        errors: dict[str, int] = {}
        for e in engines:
            for k, n in e.stats.errors.items():
                errors[k] = errors.get(k, 0) + n
        return {
            "mode": self.mode,
            "model": self.judge.model,
            "requests": sum(e.stats.requests for e in engines),
            "failed_requests": sum(e.stats.failed for e in engines),
            "judged_by_claude": self.judge.stats.claude_items,
            "judged_by_rules": self.judge.stats.fallback_items,
            "facts_by_claude": self.extractor.stats.claude_items if self.extractor else 0,
            "chunks_by_rules": self.extractor.stats.fallback_items if self.extractor else 0,
            "input_tokens": inp,
            "output_tokens": out,
            "cost": (inp * price[0] + out * price[1]) / 1_000_000 if price else None,
            "errors": errors,
        }

    def close(self) -> None:
        self.session.close()
        if self._client is not None and hasattr(self._client, "close"):
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None


def keyring_client_factory() -> Any:
    """보낼 때 키를 keyring 에서 꺼내 SDK 클라이언트를 만든다 (키는 화면·파일에 두지 않는다)."""
    from edit_document.claude import make_client
    from edit_document.keystore import KeyStoreError, load_api_key

    key = load_api_key()
    if not key:
        raise KeyStoreError("저장된 API 키가 없습니다.")
    return make_client(key)


# ---------------------------------------------------------------- 추출 정보 화면용 계산

STATUS_CONFLICT, STATUS_DIFFERENT, STATUS_OK = "⚠ 충돌", "△ 값 다름(변화·보류)", "✔ 일치"


def subject_view(facts: list[dict[str, Any]], report: dict[str, Any] | None, subject: str) -> dict[str, Any]:
    """대상 하나의 항목별 표·타임라인·개수."""
    rows = [f for f in facts if f["subject"] == subject]
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        groups.setdefault((r["attribute"], r["qualifier"]), []).append(r)
    flagged = {(f["attribute"], f["qualifier"] or "") for f in (report or {}).get("findings", [])
               if f["subject"] == subject and f["label"] == "contradiction"}

    def status(key: tuple[str, str]) -> str:
        if key in flagged:
            return STATUS_CONFLICT
        if len({r["compare_value"] for r in groups[key]}) > 1:
            return STATUS_DIFFERENT
        return STATUS_OK

    items = []
    for key, rs in sorted(groups.items()):
        values: list[str] = []
        for r in rs:
            if r["value"] not in values:
                values.append(r["value"])
        items.append({"status": status(key), "attribute_label": rs[0]["attribute_label"],
                      "qualifier": key[1], "values": " / ".join(values), "count": len(rs)})
    timeline = [{**r, "status": status((r["attribute"], r["qualifier"]))}
                for r in sorted(rows, key=lambda r: (r["seq"], r["line"]))]
    return {"facts": len(rows), "items": items, "timeline": timeline,
            "conflicts": sum(1 for k in groups if k in flagged)}
