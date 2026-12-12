"""6단계 보안 점검 — 기획서 7장 보안 원칙이 실제로 지켜지는지 확인한다 (SECURITY.md 의 점검표와 짝).

1. 로컬 모드 네트워크 요청 0  2. 원문·결과 저장 안 함(임시 파일 없음)  3. 로그·오류 메시지에 본문·파일명 없음
4. 형식·크기·페이지·압축·시간 제한  5. 내보내기 경고 / 외부 접속 차단 설정
"""

from __future__ import annotations

import ast
import json
import logging
import os
import subprocess
import sys
import textwrap
import time
import tomllib
from pathlib import Path

import pytest

from edit_document.config import DEFAULT_LIMITS, Limits
from edit_document.log import setup_logging
from edit_document.packs import builtin_pack
from edit_document.pipeline import AnalysisSession
from edit_document.reader import DocumentError, ReadTimeout, read_bytes, read_document
from edit_document.rules import RuleExtractor
from helpers import make_docx, make_pdf

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src" / "edit_document"
APP = ROOT / "app"
GUI_FILES = [APP / "desktop.py", APP / "qt_app.py", APP / "analysis.py"]     # 7단계 최종 화면

NETWORK_MODULES = {"socket", "ssl", "urllib", "http", "requests", "httpx", "aiohttp", "ftplib", "smtplib",
                   "websocket", "websockets", "xmlrpc", "telnetlib", "imaplib", "poplib"}


# ---------------------------------------------------------------- 1. 네트워크 0

def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


# 8단계 BYOK: 네트워크를 쓰는 유일한 모듈 (SDK 는 함수 안에서만 import). 로컬 모드는 이 모듈을 불러오지 않는다
BYOK_MODULE = SRC / "claude.py"
# 위 둘과 netguard(허용 범위 안에서만 허용한 호스트 IP 를 찾는다)는 함수 안에서만 import 한다
LAZY_NETWORK = {BYOK_MODULE, SRC / "netguard.py"}
SDK_MODULES = {"anthropic", "certifi", "httpx2", "httpcore2"}


def test_no_network_modules_in_engine():
    for path in [*SRC.rglob("*.py"), *GUI_FILES]:
        if path in LAZY_NETWORK:
            continue
        assert not (_imports(path) & (NETWORK_MODULES | SDK_MODULES)), path.relative_to(ROOT)


@pytest.mark.parametrize("path", sorted(LAZY_NETWORK), ids=lambda p: p.name)
def test_network_imports_only_inside_functions(path):
    """claude.py·netguard.py 를 불러오는 것만으로는 SDK·socket·ssl 이 올라오지 않는다 (모듈 맨 위 import 에 없음)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    top = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            top.add(node.module.split(".")[0])
    assert not (top & (NETWORK_MODULES | SDK_MODULES))


def test_gui_uses_no_qt_network_or_web():
    banned = ("QtNetwork", "QtWebEngine", "QtWebSockets", "QtWebChannel", "QDesktopServices")
    for path in GUI_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                used |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                used |= {node.module or ""} | {a.name for a in node.names}
            elif isinstance(node, ast.Attribute):
                used.add(node.attr)
        for name in used:
            assert not any(b in name for b in banned), f"{path.name}: {name}"
        assert "openUrl" not in used


_GUARD = '''
import os, socket
_LOG = os.environ["ED_NET_LOG"]
def _deny(*a, **k):
    with open(_LOG, "a", encoding="utf-8") as f:
        f.write("network attempt\\n")
    raise OSError("network blocked by test")
socket.socket.connect = _deny
socket.socket.connect_ex = _deny
socket.socket.sendto = _deny
socket.create_connection = _deny
socket.getaddrinfo = _deny
socket.gethostbyname = _deny
'''

_FLOW = '''
import json, sys
from helpers import make_docx, make_pdf
from edit_document.packs import builtin_pack
from edit_document.pipeline import AnalysisSession
from edit_document.report import to_json
from edit_document.rules import RuleExtractor
from edit_document.samples import sample_files
out = {}
with AnalysisSession(builtin_pack("resume"), RuleExtractor()) as s:
    for p in sample_files("resume"):
        s.add_file(p)
    s.add_bytes(make_docx(["Alpha project ran 3 months."]), "a.docx")
    s.add_bytes(make_pdf([["Alpha project ran 4 months."]]), "b.pdf")
    out["resume"] = s.analyze().report["summary"]["contradictions"]
with AnalysisSession(builtin_pack("novel"), RuleExtractor()) as s:
    for p in sample_files("novel"):
        s.add_file(p)
    out["novel"] = json.loads(to_json(s.analyze().report))["summary"]["contradictions"]
out["byok_loaded"] = [m for m in ("anthropic", "keyring", "edit_document.claude") if m in sys.modules]
print(json.dumps(out))
'''


def _guarded_run(tmp_path: Path, code: str) -> tuple[subprocess.CompletedProcess, Path, Path]:
    """소켓을 막은 새 파이썬 프로세스에서 code 를 실행 (sitecustomize → 작업 프로세스에도 적용)."""
    guard_dir = tmp_path / "guard"
    guard_dir.mkdir()
    (guard_dir / "sitecustomize.py").write_text(_GUARD, encoding="utf-8")
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    net_log = tmp_path / "net.log"
    env = {**os.environ,
           "PYTHONPATH": os.pathsep.join([str(guard_dir), str(Path(__file__).parent)]),
           "ED_NET_LOG": str(net_log), "TEMP": str(temp_dir), "TMP": str(temp_dir), "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, timeout=300)
    return done, net_log, temp_dir


def test_network_guard_itself_works(tmp_path):
    code = textwrap.dedent("""
        import socket
        try:
            socket.create_connection(("192.0.2.1", 80))   # 문서용 주소 (실제로 나가지 않음 — 막혀야 함)
        except OSError:
            pass
    """)
    done, net_log, _ = _guarded_run(tmp_path, code)
    assert done.returncode == 0 and net_log.exists()


def test_full_flow_makes_no_network_request_and_no_temp_files(tmp_path):
    """새 파이썬 프로세스(작업 프로세스 포함)에서 소켓을 막고 Kiwi 적재·읽기·분석·리포트를 끝까지 돌린다."""
    done, net_log, temp_dir = _guarded_run(tmp_path, _FLOW)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-2000:]
    result = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
    assert result["resume"] >= 1 and result["novel"] >= 1          # 실제로 분석이 돌았다
    assert result["byok_loaded"] == []                              # 로컬 모드는 BYOK 모듈을 불러오지 않는다
    assert not net_log.exists(), "네트워크 요청 시도가 있었다"
    assert list(temp_dir.iterdir()) == [], "임시 파일이 남았다"


# ---------------------------------------------------------------- 3. 로그·오류 메시지

FORBIDDEN_IN_LOG = {"label", "path", "filename", "name", "text", "evidence", "value", "values", "subject",
                    "data", "doc", "document", "characters", "sentence", "raw", "content", "body", "key", "api_key"}


def test_log_event_calls_take_no_content_variables():
    """log_event(...) 인자에 본문·파일명을 담을 만한 변수가 쓰이지 않는다 (속성 .name/.id 처럼 엔진 이름은 허용)."""
    for path in [*SRC.rglob("*.py"), *GUI_FILES]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in ast.walk(tree):
            if not (isinstance(call, ast.Call) and getattr(call.func, "id", None) == "log_event"):
                continue
            for arg in [*call.args, *(k.value for k in call.keywords)]:
                # len(text) 처럼 길이만 남기는 것은 허용
                counted = {id(n) for c in ast.walk(arg) if isinstance(c, ast.Call)
                           and getattr(c.func, "id", None) == "len" for n in ast.walk(c)}
                bare = {n.id for n in ast.walk(arg) if isinstance(n, ast.Name) and id(n) not in counted}
                assert not (bare & FORBIDDEN_IN_LOG), f"{path.name}:{call.lineno} {bare & FORBIDDEN_IN_LOG}"


def test_no_direct_logging_or_print_in_engine():
    for path in SRC.rglob("*.py"):
        if path.name in ("log.py", "__main__.py", "_parse_worker.py"):
            continue
        src = path.read_text(encoding="utf-8")
        assert "print(" not in src, path.name
        assert "logging.getLogger" not in src and "logging.info" not in src, path.name
    for path in (APP / "qt_app.py", APP / "analysis.py"):
        src = path.read_text(encoding="utf-8")
        assert "print(" not in src and "logging.getLogger" not in src, path.name


def test_logs_have_no_body_or_filename_across_whole_flow(tmp_path, caplog):
    setup_logging(logging.DEBUG)
    marker_body, marker_name = "비밀본문표식", "SECRETFILE7"
    novel = tmp_path / f"{marker_name}.txt"
    novel.write_text(f"1장\n{marker_body}. 이안은 회색 눈을 가졌다. 이안은 스물한 살이었다.\n\n"
                     "2장\n3년 후\n\n이안은 푸른 눈을 가졌다. 이안이 웃었다.", encoding="utf-8")
    docx_path = tmp_path / f"{marker_name}_b.docx"
    docx_path.write_bytes(make_docx([f"{marker_body} 이안은 스물다섯 살이었다."]))
    bad = tmp_path / f"{marker_name}_bad.pdf"
    bad.write_bytes(b"%PDF-1.4 broken")
    with caplog.at_level(logging.DEBUG):
        with AnalysisSession(builtin_pack("novel"), RuleExtractor()) as s:
            s.add_file(novel, label=marker_name)
            s.add_file(docx_path)
            with pytest.raises(DocumentError) as err:
                s.add_file(bad)
            s.analyze()
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "ingest.done" in joined and "read.error" in joined and "names.detected" in joined
    for secret in (marker_body, marker_name, "이안", "회색", str(tmp_path)):
        assert secret not in joined
        assert secret not in str(err.value)


def test_error_messages_have_no_path(tmp_path):
    missing = tmp_path / "SECRETFILE7.txt"
    with pytest.raises(DocumentError) as e1:
        read_document(missing, "D1")
    big = tmp_path / "SECRETFILE7.pdf"
    big.write_bytes(b"%PDF-" + b"0" * 2000)
    with pytest.raises(DocumentError) as e2:
        read_document(big, "D1", limits=Limits(max_file_bytes=1000))
    for e in (e1, e2):
        assert "SECRETFILE7" not in str(e.value) and str(tmp_path) not in str(e.value)


# ---------------------------------------------------------------- 4. 제한

def test_read_timeout_stops_the_parser():
    # 작업 프로세스가 끝나기 전에 제한 시간이 지나면 프로세스를 끝내고 ReadTimeout
    with pytest.raises(ReadTimeout):
        read_bytes(make_pdf([["a"]]), "pdf", "D1", "t", Limits(max_seconds=0.01))
    with pytest.raises(ReadTimeout):
        read_bytes(make_docx(["a"]), "docx", "D1", "t", Limits(max_seconds=0.01))


def test_worker_reports_parser_errors_by_type():
    from edit_document.reader import ArchiveTooLarge, TooManyPages
    with pytest.raises(TooManyPages):
        read_bytes(make_pdf([["a"], ["b"]]), "pdf", "D1", "t", Limits(max_pdf_pages=1))
    with pytest.raises(ArchiveTooLarge):
        read_bytes(make_docx(["a"]), "docx", "D1", "t", Limits(max_docx_uncompressed_bytes=10))


@pytest.mark.parametrize("ext", [".hwp", ".docm", ".exe", ".zip", ".html"])
def test_only_txt_docx_pdf(tmp_path, ext):
    p = tmp_path / f"x{ext}"
    p.write_bytes(b"PK\x03\x04")
    with pytest.raises(DocumentError):
        read_document(p, "D1")


# ---------------------------------------------------------------- 5. 화면 설정 · 저장 안 함

def test_streamlit_config_is_local_only():
    cfg = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert cfg["server"]["address"] == "127.0.0.1"
    assert cfg["browser"]["gatherUsageStats"] is False
    assert cfg["client"]["showErrorDetails"] is False
    assert cfg["server"]["maxUploadSize"] * 1024 * 1024 == DEFAULT_LIMITS.max_file_bytes


def test_export_needs_confirmation():
    src = (ROOT / "app" / "streamlit_app.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    exports = [c for c in ast.walk(tree) if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "download_button"
               and any(isinstance(a, ast.Constant) and a.value == "리포트 내보내기" for a in c.args)]
    assert exports, "리포트 내보내기 버튼을 찾지 못함"
    disabled = [k for k in exports[0].keywords if k.arg == "disabled"]
    assert disabled and "ok" in ast.unparse(disabled[0].value)     # 확인 체크 전에는 누를 수 없다
    assert "원문 근거 문장이 포함됩니다" in src


def test_worker_module_has_no_side_effects_on_import():
    # 작업 프로세스 모듈은 import 만으로 아무것도 실행하지 않는다
    code = textwrap.dedent("""
        import edit_document._parse_worker as w
        print("ok")
    """)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    assert done.stdout.strip() == b"ok"


# ---------------------------------------------------------------- 7단계: 최종 화면 · 설치 파일

def _functions_containing(tree: ast.AST, needle: str) -> set[str]:
    """needle 을 부르는 코드가 들어 있는 가장 안쪽 함수 이름들."""
    found: set[str] = set()
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inner = {id(n) for c in fn.body for n in ast.walk(c)
                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n is not fn}
            for node in ast.walk(fn):
                if id(node) in inner:
                    continue
                if isinstance(node, ast.Call) and needle in ast.unparse(node.func):
                    found.add(fn.name)
    return found


def test_gui_saves_nothing_by_itself():
    """화면 코드는 설정(QSettings)·최근 파일을 만들지 않고, 사용자가 고른 곳에 내보낼 때만 파일을 쓴다."""
    src = (APP / "qt_app.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    assert _functions_containing(tree, "QSettings") == {"no_dialog_history"}     # 대화상자 기록을 되돌릴 때만
    assert _functions_containing(tree, "write_text") == {"write_file"}
    assert "open(" not in src and "write_bytes" not in src
    assert "DontUseNativeDialog" in src                     # Windows 기본 대화상자는 최근 파일 이름을 시스템에 남긴다
    for path in GUI_FILES:
        assert "recent" not in path.read_text(encoding="utf-8").lower(), path.name


def test_gui_export_needs_confirmation():
    src = (APP / "qt_app.py").read_text(encoding="utf-8")
    assert 'EXPORT_WARNING = "원문 근거 문장이 포함됩니다. 확인했습니다."' in src
    # 동작은 tests/test_desktop.py::test_report_export_needs_confirmation


def test_network_guard_blocks_sockets_in_new_process():
    code = textwrap.dedent("""
        import socket
        from edit_document.netguard import NetworkBlocked, blocked_attempts, install_network_guard
        install_network_guard()
        for call in (lambda: socket.create_connection(("192.0.2.1", 80), timeout=1),
                     lambda: socket.getaddrinfo("example.com", 443)):
            try:
                call()
            except NetworkBlocked:
                pass
            else:
                raise SystemExit("not blocked")
        print(blocked_attempts())
    """)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert done.stdout.strip() == b"2"


def test_worker_command_for_installed_app():
    from edit_document.reader import WORKER_FLAG, worker_command
    assert worker_command(frozen=False, executable="py") == ["py", "-m", "edit_document._parse_worker"]
    assert worker_command(frozen=True, executable="C:/App/EditDocument.exe") == ["C:/App/EditDocument.exe", WORKER_FLAG]


def _worker_payload(fmt: str, data: bytes) -> bytes:
    import dataclasses
    header = json.dumps({"fmt": fmt, "limits": dataclasses.asdict(DEFAULT_LIMITS)}).encode("utf-8")
    return len(header).to_bytes(4, "big") + header + data


def test_desktop_entry_dispatches_worker_mode():
    """설치 파일과 같은 경로: 진입 스크립트에 작업 모드 인자를 주면 화면 없이 해석만 한다 (PySide6 를 불러오지 않음)."""
    from edit_document.reader import WORKER_FLAG
    probe = textwrap.dedent(f"""
        import runpy, sys
        sys.argv = [r"{APP / 'desktop.py'}", "{WORKER_FLAG}"]
        try:
            runpy.run_path(sys.argv[0], run_name="__main__")
        except SystemExit:
            pass
        sys.stderr.write("PYSIDE=" + str(any(m.startswith("PySide6") for m in sys.modules)))
    """)
    done = subprocess.run([sys.executable, "-c", probe], input=_worker_payload("docx", make_docx(["가나다 3개월"])),
                          capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    result = json.loads(done.stdout.decode("ascii"))
    assert result["ok"] and "3개월" in result["text"]
    assert b"PYSIDE=False" in done.stderr


def test_desktop_self_check_offline_without_temp_files(tmp_path):
    """설치 확인 모드를 소켓을 막은 새 프로세스에서: DOCX·PDF 분석, 네트워크 시도 0, 임시 파일 0."""
    a = tmp_path / "a.docx"
    a.write_bytes(make_docx(["'Alpha' 프로젝트는 3개월 동안 진행했습니다."]))
    b = tmp_path / "b.pdf"
    b.write_bytes(make_pdf([["'Alpha' project ran 4 months."]]))
    code = (f"import sys; sys.argv = [r'{APP / 'desktop.py'}', '--self-check', r'{a}', r'{b}'];"
            "import runpy; runpy.run_path(sys.argv[0], run_name='__main__')")
    done, net_log, temp_dir = _guarded_run(tmp_path, code)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-2000:]
    result = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
    assert result["ok"] and result["documents"] == 2 and result["errors"] == 0 and result["facts"] >= 1
    assert result["network_attempts"] == 0 and not net_log.exists()
    assert list(temp_dir.iterdir()) == []


# 설치 파일 (installer/build.ps1 로 만든 뒤에만 돈다)
FROZEN_EXE = ROOT / "dist" / "EditDocument" / "EditDocument.exe"
frozen = pytest.mark.skipif(not FROZEN_EXE.exists(), reason="설치 파일을 아직 만들지 않음 (installer/build.ps1)")


@frozen
def test_frozen_exe_has_no_console_window():
    import struct
    data = FROZEN_EXE.read_bytes()[:4096]
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    subsystem = struct.unpack_from("<H", data, pe + 24 + 68)[0]
    assert subsystem == 2                                    # IMAGE_SUBSYSTEM_WINDOWS_GUI (콘솔 창 없음)


@frozen
def test_frozen_exe_analyzes_docx_pdf_offline(tmp_path):
    """설치 파일 자체로: 작업 프로세스(같은 exe + 작업 모드 인자)로 DOCX·PDF 를 읽고 분석. 네트워크 시도 0, 임시 파일 0."""
    a = tmp_path / "a.docx"
    a.write_bytes(make_docx(["'Alpha' 프로젝트는 3개월 동안 진행했습니다."]))
    b = tmp_path / "b.pdf"
    b.write_bytes(make_pdf([["'Alpha' project ran 4 months."]]))
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    env = {**os.environ, "TEMP": str(temp_dir), "TMP": str(temp_dir)}
    env.pop("PYTHONPATH", None)
    done = subprocess.run([str(FROZEN_EXE), "--self-check", str(a), str(b)], env=env, capture_output=True,
                          timeout=180, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stdout[-500:]
    result = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
    assert result["frozen"] and result["ok"] and result["documents"] == 2 and result["errors"] == 0 and result["facts"] >= 1
    assert result["network_attempts"] == 0
    assert list(temp_dir.iterdir()) == [], "설치 파일이 임시 폴더에 파일을 남겼다 (onefile 은 쓰지 않는다)"


@frozen
def test_frozen_worker_timeout_kills_process(monkeypatch):
    from edit_document import reader
    from edit_document.reader import WORKER_FLAG
    monkeypatch.setattr(reader, "worker_command", lambda: [str(FROZEN_EXE), WORKER_FLAG])
    assert reader.read_bytes(make_docx(["가나다"]), "docx", "D1", "t").text.strip() == "가나다"
    with pytest.raises(ReadTimeout):
        read_bytes(make_pdf([["a"]]), "pdf", "D1", "t", Limits(max_seconds=0.01))
    time.sleep(0.5)
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq EditDocument.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    assert "EditDocument.exe" not in out, "제한 시간 뒤에도 작업 프로세스가 남았다"


@frozen
def test_frozen_bundle_has_kiwi_model_and_no_network_qt():
    internal = FROZEN_EXE.parent / "_internal"
    assert (internal / "kiwipiepy_model" / "sj.morph").exists()          # Kiwi 모델 동봉
    names = {p.name for p in internal.rglob("*")}
    for banned in ("Qt6Network.dll", "Qt6WebEngineCore.dll", "QtNetwork.pyd", "qtuiotouchplugin.dll"):
        assert banned not in names
