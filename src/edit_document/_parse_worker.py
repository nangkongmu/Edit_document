"""DOCX·PDF 해석 작업 프로세스 (6단계 보안 점검).

reader._parse_isolated 가 `reader.worker_command()` 로 띄운다:
  개발판 `python -m edit_document._parse_worker`, 설치 파일 `EditDocument.exe --edit-document-parse-worker`.
  입력(stdin):  4바이트 머리 길이 + JSON 머리 {"fmt": "pdf", "limits": {...}} + 파일 바이트
  출력(stdout): JSON {"ok": true, "text": "...", "starts": [...]}
                또는 {"ok": false, "error": "예외 이름", "message": "한국어 메시지"}
제한 시간이 지나면 부모가 이 프로세스를 끝낸다. 로그·임시 파일을 남기지 않고, 네트워크를 쓰지 않는다.
"""

from __future__ import annotations

import json
import sys
import time


def run(raw: bytes) -> dict:
    from .config import Limits
    from .reader import DocumentError, _read_docx, _read_pdf

    n = int.from_bytes(raw[:4], "big")
    header = json.loads(raw[4:4 + n].decode("utf-8"))
    data = raw[4 + n:]
    limits = Limits(**header["limits"])
    started = time.monotonic()
    try:
        if header["fmt"] == "docx":
            text, starts = _read_docx(data, limits, started), ()
        elif header["fmt"] == "pdf":
            text, starts = _read_pdf(data, limits, started)
        else:
            return {"ok": False, "error": "UnsupportedFormat", "message": "지원하지 않는 형식입니다."}
        return {"ok": True, "text": text, "starts": list(starts)}
    except DocumentError as e:
        return {"ok": False, "error": type(e).__name__, "message": str(e)}
    except Exception:
        return {"ok": False, "error": "CorruptDocument", "message": "문서를 읽을 수 없습니다. 손상된 파일일 수 있습니다."}


def main() -> int:
    from .netguard import install_network_guard
    install_network_guard(strict=True)          # 작업 프로세스는 BYOK 허용 범위도 열 수 없다
    result = run(sys.stdin.buffer.read())
    sys.stdout.buffer.write(json.dumps(result).encode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
