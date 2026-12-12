r"""문서 일관성 검사기 — 데스크톱 앱 진입점 (7단계, PySide6). 설치 파일(PyInstaller)도 이 파일로 만든다.

    .venv\Scripts\python app\desktop.py                     화면 열기
    EditDocument.exe                                        (설치 파일) 화면 열기

같은 실행 파일이 인자에 따라 세 가지로 동작한다:
    --edit-document-parse-worker   DOCX·PDF 해석 작업 프로세스 (reader.worker_command 가 띄움, 화면 없음)
    --self-check [--pack ID] FILE…  설치 확인: 화면 없이 분석해 개수만 JSON 으로 표준 출력에 쓴다 (본문·파일명 없음)
    --byok-check                    설치 확인 (8단계): BYOK 용 SDK·인증서·keyring 이 동작하는지 (네트워크·키 없이)
    (없음)                          화면

어느 경우든 먼저 네트워크 차단 장치(netguard)를 설치한다. 작업 모드는 PySide6 를 불러오지 않는다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):          # 소스에서 실행: src/ 와 app/ 를 찾을 수 있게
    _ROOT = Path(__file__).resolve().parent.parent
    for _p in (_ROOT / "src", _ROOT / "app"):
        if str(_p) not in sys.path:
            sys.path.insert(0, str(_p))

from edit_document.netguard import blocked_attempts, install_network_guard  # noqa: E402
from edit_document.reader import WORKER_FLAG  # noqa: E402

SELF_CHECK_FLAG = "--self-check"
BYOK_CHECK_FLAG = "--byok-check"


def self_check(args: list[str]) -> int:
    """설치 파일이 이 PC 에서 혼자 동작하는지 확인 (네트워크·화면 없이). 결과는 개수만."""
    from analysis import run_analysis

    pack_id = "resume"
    if args[:1] == ["--pack"] and len(args) >= 2:
        pack_id, args = args[1], args[2:]
    out = run_analysis(pack_id, [(Path(a).name, Path(a)) for a in args], "")
    s = out.report["summary"]
    result = {"ok": not out.errors, "documents": s["documents"], "facts": s["facts"],
              "contradictions": s["contradictions"], "errors": len(out.errors),
              "network_attempts": blocked_attempts(), "frozen": bool(getattr(sys, "frozen", False))}
    if sys.stdout is not None:
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()
    return 0 if result["ok"] else 1


def byok_check() -> int:
    """설치 확인 (8단계): BYOK 에 필요한 SDK·인증서·keyring 이 이 실행 파일에서 동작하는가. 네트워크·키 없이."""
    from edit_document.claude import byok_runtime_check

    result = {**byok_runtime_check(), "network_attempts": blocked_attempts(),
              "frozen": bool(getattr(sys, "frozen", False))}
    result["ok"] = bool(result.get("client")) and result.get("ca_certs", 0) > 0 and "keyring" in result
    if sys.stdout is not None:
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    install_network_guard(strict=argv[:1] == [WORKER_FLAG])    # 작업 프로세스는 허용 범위를 열 수 없게
    if argv[:1] == [WORKER_FLAG]:
        from edit_document._parse_worker import main as worker_main
        return worker_main()
    if argv[:1] == [SELF_CHECK_FLAG]:
        return self_check(argv[1:])
    if argv[:1] == [BYOK_CHECK_FLAG]:
        return byok_check()
    from qt_app import run_gui
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
