"""명령줄 진입점 (GUI 전 단계의 '빈 앱').

    python -m edit_document              버전과 모드 안내
    python -m edit_document inspect FILE 문서를 읽고 분할 결과 개수만 표시 (본문은 출력하지 않음)
"""

from __future__ import annotations

import argparse
import sys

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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
