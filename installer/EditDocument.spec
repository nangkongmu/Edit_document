# -*- mode: python ; coding: utf-8 -*-
# 문서 일관성 검사기 설치 파일 (7단계). 만들기: installer\build.ps1
#
# - onedir(폴더) 방식만 쓴다. onefile 은 실행할 때마다 %TEMP% 에 풀어 놓아 '임시 파일 없음' 원칙에 어긋나고,
#   부모·자식 두 프로세스로 돌아 제한 시간이 지난 작업 프로세스를 끝내기도 어렵다.
# - console=False: 콘솔 창 없음. DOCX·PDF 작업 프로세스는 같은 exe 에 --edit-document-parse-worker 를 준다.
# - Kiwi 모델(kiwipiepy_model)을 동봉한다. 자동 다운로드·업데이트 기능은 없다.
# - 네트워크·웹 관련 Qt 모듈과 개발 전용 패키지는 넣지 않는다.

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"
PKG = SRC / "edit_document"

datas = collect_data_files("kiwipiepy_model")
datas += [(str(p), f"edit_document/packs") for p in (PKG / "packs").glob("*.yaml")]
for d in (PKG / "samples").iterdir():
    if d.is_dir() and d.name != "__pycache__":
        datas += [(str(p), f"edit_document/samples/{d.name}") for p in d.glob("*.txt")]

hiddenimports = collect_submodules("kiwipiepy") + collect_submodules("edit_document.rules") + \
    collect_submodules("edit_document.packs") + ["kiwipiepy_model", "edit_document._parse_worker", "docx", "pypdf"]
# kiwipiepy_model: 모델 파일(datas)과 함께 그 위치를 알려 주는 __init__.py(get_model_path)도 넣어야 한다
# 8단계 BYOK: Claude SDK(함수 안에서만 import)·인증서 묶음·keyring(Windows 자격 증명 관리자 백엔드는 entry point 로 찾음)
hiddenimports += ["edit_document.claude", "edit_document.keystore", "anthropic", "certifi"] + \
    collect_submodules("keyring.backends")
datas += collect_data_files("certifi") + copy_metadata("keyring") + copy_metadata("anthropic")

excludes = [
    # 개발·평가·시험판 전용
    "pytest", "_pytest", "pandas", "pyarrow", "streamlit", "altair", "tornado", "edit_document.evaluation",
    "tkinter", "IPython", "matplotlib",
    "PIL",                                  # pypdf 의 이미지 추출용 (글자만 읽으므로 필요 없음)
    # 네트워크·웹 Qt 모듈 (화면은 QtCore·QtGui·QtWidgets 만 쓴다)
    "PySide6.QtNetwork", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebSockets",
    "PySide6.QtWebChannel", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtMultimedia",
]

a = Analysis(
    [str(ROOT / "app" / "desktop.py")],
    pathex=[str(SRC), str(ROOT / "app")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
# Qt 네트워크 DLL 과, 그것을 쓰는 TUIO 터치 플러그인(UDP 로 입력을 받음)을 뺀다
NETWORK_BINARIES = ("qt6network", "qtuiotouchplugin")
a.binaries = [b for b in a.binaries if not any(x in b[0].lower() for x in NETWORK_BINARIES)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EditDocument",
    debug=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="EditDocument",
)
