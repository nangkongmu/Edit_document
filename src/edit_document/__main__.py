"""명령줄 진입점 (GUI 전 단계의 '빈 앱').

    python -m edit_document              버전과 모드 안내
    python -m edit_document inspect FILE 문서를 읽고 분할 결과 개수만 표시 (본문은 출력하지 않음)
    python -m edit_document analyze FILE [FILE ...] [--pack resume] [--json OUT]
                                         모순 탐지 (여러 파일이면 문서 간 비교 포함)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import LOCAL_MODE_NOTICE, __version__
from .log import setup_logging
from .models import Document
from .reader import DocumentError, read_document
from .splitter import Splitter


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):      # Windows 콘솔(cp949)에서 한글 깨짐 방지
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="edit_document", description="문서 일관성 검사기")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-v", "--verbose", action="store_true", help="처리 로그 표시 (본문 미포함)")
    sub = parser.add_subparsers(dest="cmd")
    p_inspect = sub.add_parser("inspect", help="문서를 읽고 장·문단·문장 수를 표시")
    p_inspect.add_argument("file")
    p_analyze = sub.add_parser("analyze", help="문서의 모순을 찾아 표시")
    p_analyze.add_argument("files", nargs="+")
    p_analyze.add_argument("--pack", default="resume", help="도메인 팩 (기본: resume)")
    p_analyze.add_argument("--json", metavar="OUT", help="리포트를 JSON 파일로 저장 (원문 근거 문장 포함)")
    args = parser.parse_args(argv)

    if args.verbose:
        setup_logging()

    print(f"문서 일관성 검사기 v{__version__} · 무료 로컬 모드 — {LOCAL_MODE_NOTICE}", flush=True)

    if args.cmd == "inspect":
        try:
            doc: Document = read_document(args.file, "D1")
        except DocumentError as e:
            print(f"열 수 없음: {e}", file=sys.stderr)
            return 2
        split = Splitter().split(doc)
        print(f"형식 {doc.fmt.upper()} · {len(doc.text):,}자"
              + (f" · {len(doc.page_starts)}쪽" if doc.page_starts else ""))
        print(f"장 {len(split.chapters)}개 · 문단 {len(split.paragraphs)}개 · 문장 {split.sentence_count}개")
    elif args.cmd == "analyze":
        return _analyze(args)
    return 0


def _analyze(args: argparse.Namespace) -> int:
    from .packs import builtin_pack, builtin_pack_ids
    from .pipeline import AnalysisSession
    from .report import to_json
    from .rules import RuleExtractor

    if args.pack not in builtin_pack_ids():
        print(f"도메인 팩이 없습니다. 사용 가능: {', '.join(builtin_pack_ids())}", file=sys.stderr)
        return 2
    with AnalysisSession(builtin_pack(args.pack), RuleExtractor()) as session:
        for f in args.files:
            try:
                session.add_file(f)
            except DocumentError as e:
                print(f"열 수 없음: {e}", file=sys.stderr)
                return 2
        report = session.analyze().report

    s = report["summary"]
    b = s["contradictions_by_band"]
    print(f"문서 {s['documents']}개 · 사실 {s['facts']}개 · 후보 {s['candidates']}쌍")
    refs = [d["label"] for d in report["documents"] if d.get("reference")]
    if refs:
        print(f"설정 문서 {len(refs)}개({', '.join(refs)})는 올린 순서와 상관없이 원고보다 먼저 읽었습니다.")
    print(f"모순 {s['contradictions']}건 (높음 {b['high']} · 중간 {b['medium']} · 낮음 {b['low']}) "
          f"· 변화로 판단 {s['changes']}건 · 보류 {s['unknown']}건")
    band_name = {"high": "높음", "medium": "중간", "low": "낮음(확인 필요)"}
    label_name = {"contradiction": "모순", "change": "변화", "unknown": "보류"}
    for f in report["findings"]:
        q = f" · {f['qualifier']}" if f["qualifier"] else ""
        print(f"\n[{f['id']}] {label_name[f['label']]} · 신뢰도 {band_name[f['band']]} · "
              f"{f['subject']} · {f['attribute_label']}{q}")
        print(f"  {f['reason']}")
        for side in ("a", "b"):
            print(f"  - {f[side]['where']}: {f[side]['evidence']}")
    if args.json:
        Path(args.json).write_text(to_json(report), encoding="utf-8")
        print("\n리포트를 저장했습니다. 원문 근거 문장이 포함되어 있으니 공유할 때 주의하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
