"""문서 일관성 검사기 — 최종 화면 (7단계, PySide6).

화면: ① 새 분석 → ② 모순 리포트 → ③ 추출 정보.  Streamlit 시험판(app/streamlit_app.py)의 흐름을 옮겼다.
보안 원칙 (SECURITY.md):
- 네트워크를 쓰지 않는다 (QtNetwork·웹 엔진을 불러오지 않음, 진입점에서 netguard 설치).
- 원문·결과를 저장하지 않는다. 설정(QSettings)·최근 파일 목록을 만들지 않는다.
  Qt 파일 대화상자가 남기는 '최근 폴더' 기록(QtProject/FileDialog)은 대화상자를 닫은 뒤 원래대로 되돌린다.
  Windows 기본 대화상자는 최근 파일 이름을 시스템에 남기므로 Qt 대화상자를 쓴다.
- 로그는 log_event() 만, 본문·파일명·경로 없이. Qt 내부 메시지도 종류만 남긴다.
- 문서 내용은 일반 글자(PlainText)나 escape 한 글자로만 화면에 넣는다 (문서 속 HTML 이 해석되지 않게).
- 분석은 작업 스레드(QThread)에서 돌려 화면이 멈추지 않는다.

Claude 고급 분석 (8단계 BYOK, 사용자가 고를 때만):
- 사용자의 Anthropic API 키는 Windows 자격 증명 관리자(keyring)에만 저장한다. 화면·파일·로그에 두지 않는다.
- 보내기 전에 보낼 내용·분량·예상 비용을 보여 주고 '보내기'를 누른 요청만 보낸다 (추출·판정 단계마다 따로 확인).
- 무료 로컬 모드에서는 BYOK 모듈(SDK·keyring)을 불러오지 않는다.
"""

from __future__ import annotations

import logging
import sys
import time
from contextlib import contextmanager
from datetime import date
from html import escape
from pathlib import Path
from typing import Any, Callable, Iterator

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QtMsgType, Signal, qInstallMessageHandler
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSizePolicy,
    QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from analysis import (BAND_TEXT, BYOK_MODES, REFERENCE_MARK, STATUS_CONFLICT, STATUS_DIFFERENT, STATUS_OK,
                      AnalysisOutput, ByokRun, keyring_client_factory, run_analysis, subject_view)
from edit_document import LOCAL_MODE_NOTICE, __version__
from edit_document.config import DEFAULT_LIMITS
from edit_document.feedback import FeedbackLog
from edit_document.log import log_event
from edit_document.packs import builtin_pack
from edit_document.report import to_json
from edit_document.samples import sample_characters, sample_files

# ---------------------------------------------------------------- 디자인 (우드 톤, SPEC)

C = {
    "bg": "#FAF6EF", "accent": "#6B4A35", "text": "#3D2F25",
    "high": "#B5473A", "medium": "#C98A2B", "low": "#8C7B6B", "ok": "#5F7F4E",
    "panel": "#F1E8DA", "line": "#E6DCCB", "mark": "#F3D9A4",
}
LABEL_TEXT = {"contradiction": "모순", "change": "변화로 판단", "unknown": "보류"}
DOC_TYPES = {
    "resume": "자소서·이력서",
    "novel": "소설·시나리오·웹소설",
    "report": "보고서·계약서 (준비 중)",
}
READY = {"resume", "novel"}
SAMPLE_HELP = {
    "resume": "불일치를 일부러 심어 둔 가상 자소서 3개로 분석해 봅니다.",
    "novel": "불일치를 일부러 심어 둔 가상 원고 2편(등장인물 이름 포함)으로 분석해 봅니다.",
}
SENSITIVITY = {
    "높음 — 확인 필요 항목까지 모두": ("high", "medium", "low"),
    "보통 — 신뢰도 중간 이상": ("high", "medium"),
    "낮음 — 확실한 것만": ("high",),
}
PAGES = {"new": "① 새 분석", "report": "② 모순 리포트", "facts": "③ 추출 정보"}
EXPORT_WARNING = "원문 근거 문장이 포함됩니다. 확인했습니다."
FILE_FILTER = "문서 (*.txt *.docx *.pdf)"
STATUS_COLOR = {STATUS_CONFLICT: C["high"], STATUS_DIFFERENT: C["medium"], STATUS_OK: C["ok"]}  # 초록은 '일치'만

# 분석 방식 (8단계 BYOK)
ENGINES = {
    "local": "무료 로컬 모드 (규칙 기반) — 문서가 이 PC 밖으로 나가지 않습니다",
    "judge": "Claude 고급 분석 · 판정만 (BYOK) — 후보 쌍의 근거 문장만 보냅니다",
    "extract": "Claude 고급 분석 · 추출까지 (BYOK) — 문서 본문을 보내 사실 추출도 Claude가 합니다",
}
BYOK_NOTICE = ("⚠️ Claude 고급 분석: 보내기 전에 보낼 내용·분량·예상 비용을 보여 드리고, "
               "'보내기'를 누른 내용만 Anthropic API로 보냅니다.")
BYOK_HELP = ("본인 Anthropic API 키를 씁니다 (요금은 본인 계정에 청구). 키는 Windows 자격 증명 관리자에만 저장하고 "
             "파일·로그에 남기지 않습니다. 파일 이름·경로는 보내지 않습니다.")
BYOK_ERROR_TEXT = {
    "AuthenticationError": "API 키가 올바르지 않거나 만료되었습니다. 키를 다시 입력해 주세요.",
    "PermissionDeniedError": "이 API 키로는 이 모델을 쓸 수 없습니다.",
    "NotFoundError": "모델을 찾지 못했습니다.",
    "RateLimitError": "요청 한도에 걸렸습니다. 잠시 뒤 다시 시도해 주세요.",
    "APIConnectionError": "Anthropic API에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.",
    "APITimeoutError": "응답이 너무 늦어 중단했습니다.",
    "InternalServerError": "Anthropic 서버 오류입니다. 잠시 뒤 다시 시도해 주세요.",
    "BadRequestError": "요청이 거절되었습니다 (요청 형식 오류).",
    "refusal": "Claude가 일부 요청을 거절했습니다.",
    "max_tokens": "응답이 길이 제한에 걸렸습니다.",
    "bad_json": "응답 형식이 맞지 않았습니다.",
    "no_text": "응답 형식이 맞지 않았습니다.",
    "NetworkBlocked": "허용하지 않은 네트워크 사용이 막혔습니다.",
    "KeyStoreError": "저장된 API 키를 읽지 못했습니다.",
}

STYLE = f"""
QWidget {{ background: {C['bg']}; color: {C['text']}; font-family: "Malgun Gothic", "맑은 고딕", sans-serif;
          font-size: 10pt; }}
QFrame#sidebar, #sidebar QLabel, #sidebar QRadioButton {{ background: {C['panel']}; }}
QLabel#h1 {{ font-size: 17pt; font-weight: 700; }}
QLabel#h2 {{ font-size: 12pt; font-weight: 700; margin-top: 6px; }}
QLabel#caption {{ color: {C['low']}; font-size: 9pt; }}
QLabel#notice {{ background: #EFE6D6; border-left: 4px solid {C['accent']}; padding: 8px 12px; }}
QLabel#ok {{ background: #EFE6D6; border-left: 4px solid {C['ok']}; padding: 8px 12px; }}
QLabel#legal {{ background: #F6E7E4; border-left: 4px solid {C['high']}; padding: 8px 12px; }}
QLabel#error {{ background: #F6E7E4; color: {C['high']}; padding: 6px 10px; border-radius: 4px; }}
QFrame#card {{ background: #FFFFFF; border: 1px solid {C['line']}; border-radius: 8px; }}
QFrame#card QLabel {{ background: #FFFFFF; }}
QLabel#evidence {{ background: #FFFFFF; border: 1px solid {C['line']}; border-radius: 8px; padding: 8px 10px; }}
QFrame#metric {{ background: #FFFFFF; border: 1px solid {C['line']}; border-radius: 8px; }}
QFrame#metric QLabel {{ background: #FFFFFF; }}
QPushButton {{ background: #FFFFFF; border: 1px solid #D9CBB5; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: {C['accent']}; }}
QPushButton:checked, QPushButton[primary="true"], QPushButton[selected="true"] {{
    background: {C['accent']}; color: #FFFFFF; border-color: {C['accent']}; }}
QPushButton:disabled {{ background: #F4EEE4; color: #B8AA98; border-color: {C['line']}; }}
#sidebar QPushButton {{ text-align: left; }}
QComboBox, QPlainTextEdit, QListWidget, QTableWidget {{ background: #FFFFFF; border: 1px solid #D9CBB5;
    border-radius: 4px; }}
QHeaderView::section {{ background: {C['panel']}; border: none; padding: 4px; font-weight: 600; }}
QCheckBox::indicator, QRadioButton::indicator, QListView::indicator {{ width: 14px; height: 14px;
    border: 1px solid {C['low']}; background: #FFFFFF; border-radius: 3px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked, QListView::indicator:checked {{
    background: {C['accent']}; border-color: {C['accent']}; }}
QProgressBar {{ border: 1px solid #D9CBB5; border-radius: 4px; background: #FFFFFF; height: 8px; }}
QProgressBar::chunk {{ background: {C['accent']}; }}
"""


# ---------------------------------------------------------------- 작은 부품

def label(text: str = "", name: str | None = None, rich: bool = False) -> QLabel:
    """문서 내용이 들어갈 수 있는 글자는 rich=False(PlainText). rich=True 는 escape 한 글자에만 쓴다."""
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    w.setWordWrap(True)
    if name:
        w.setObjectName(name)
    return w


def button(text: str, primary: bool = False, name: str | None = None) -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if primary:
        b.setProperty("primary", True)
    if name:
        b.setObjectName(name)
    return b


def set_selected(b: QPushButton, on: bool) -> None:
    b.setProperty("selected", on)
    b.style().unpolish(b)
    b.style().polish(b)


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()              # 지우기 전까지 남아 겹쳐 보이지 않게
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


def metric_card(title: str, value: int, color: str) -> QFrame:
    f = QFrame()
    f.setObjectName("metric")
    v = QVBoxLayout(f)
    t = label(title, "caption")
    n = QLabel(str(value))
    n.setStyleSheet(f"font-size: 20pt; font-weight: 700; color: {color};")
    v.addWidget(t)
    v.addWidget(n)
    return f


def evidence_html(side: dict) -> str:
    """근거 문장 (값 강조). 문서 글자는 모두 escape 한다."""
    ev = side["evidence"]
    loc = side["location"]
    vs, ve = loc.get("value_start"), loc.get("value_end")
    if vs is not None and ve is not None and 0 <= vs - loc["start"] <= ve - loc["start"] <= len(ev):
        a, b = vs - loc["start"], ve - loc["start"]
        body = (escape(ev[:a]) + f'<span style="background:{C["mark"]}; font-weight:700;">'
                + escape(ev[a:b]) + "</span>" + escape(ev[b:]))
    else:
        body = escape(ev)
    html = f'<div style="color:{C["low"]}; font-size:9pt;">{escape(side["where"])}</div><div>{body}</div>'
    if side.get("also_at"):
        html += (f'<div style="color:{C["low"]}; font-size:8pt;">같은 값이 {len(side["also_at"])}곳 더: '
                 + escape(" / ".join(side["also_at"])) + "</div>")
    return html


# ---------------------------------------------------------------- 파일 대화상자 (경로 기록 남기지 않기)

_QT_DIALOG_GROUP = "FileDialog"
_QT_DIALOG_KEYS = ("history", "lastVisited")


@contextmanager
def no_dialog_history() -> Iterator[None]:
    """Qt 파일 대화상자는 닫힐 때 최근 폴더(history·lastVisited)를 QtProject 설정에 쓴다.
    대화상자를 연 동안만 두고, 끝나면 열기 전 값으로 되돌린다 (다른 Qt 프로그램 기록은 그대로)."""
    s = QSettings(QSettings.Scope.UserScope, "QtProject")
    s.beginGroup(_QT_DIALOG_GROUP)
    before = {k: (s.contains(k), s.value(k)) for k in _QT_DIALOG_KEYS}
    s.endGroup()
    try:
        yield
    finally:
        s = QSettings(QSettings.Scope.UserScope, "QtProject")
        s.beginGroup(_QT_DIALOG_GROUP)
        for k, (had, value) in before.items():
            if had:
                s.setValue(k, value)
            else:
                s.remove(k)
        s.endGroup()
        s.sync()


def _run_dialog(parent: QWidget, mode: str, title: str, suggested: str = "") -> list[str]:
    import shiboken6

    with no_dialog_history():
        dlg = QFileDialog(parent, title)
        dlg.setOption(QFileDialog.Option.DontUseNativeDialog, True)   # Windows 최근 파일 기록을 남기지 않음
        if mode == "open":
            dlg.setFileMode(QFileDialog.FileMode.ExistingFiles)
            dlg.setNameFilter(FILE_FILTER)
        else:
            dlg.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
            dlg.setNameFilter("JSON (*.json)")
            dlg.setDefaultSuffix("json")
            dlg.selectFile(suggested)
        chosen = dlg.selectedFiles() if dlg.exec() else []
        shiboken6.delete(dlg)               # 여기서 기록을 쓰게 한 뒤 되돌린다
    return chosen


def ask_open_paths(parent: QWidget) -> list[str]:
    return _run_dialog(parent, "open", "문서 불러오기")


def ask_save_path(parent: QWidget, suggested: str) -> str | None:
    chosen = _run_dialog(parent, "save", "내보내기", suggested)
    return chosen[0] if chosen else None


# ---------------------------------------------------------------- BYOK 대화상자 (8단계)

def ask_api_key(parent: QWidget) -> str | None:
    """API 키 입력 (가려서 보임). 돌려준 키는 바로 keyring 에 저장하고 화면에 두지 않는다."""
    key, ok = QInputDialog.getText(
        parent, "Anthropic API 키",
        "Anthropic API 키를 붙여 넣어 주세요 ('sk-ant-' 로 시작).\n"
        "키는 Windows 자격 증명 관리자에만 저장하고, 파일·로그에 남기지 않습니다.\n"
        "키는 Claude Console(platform.claude.com)의 API Keys 에서 만들 수 있습니다.",
        QLineEdit.EchoMode.Password)
    return key.strip() if ok and key.strip() else None


def send_summary(plan: Any) -> str:
    """전송 확인 문구 (SPEC 문구 + 분량·받는 곳·비용). 문서 내용은 넣지 않는다."""
    from edit_document.claude import format_cost

    lines = [plan.notice(), ""]
    if plan.kind == "judge":
        lines.append(f"보낼 내용: 후보 쌍 {plan.pairs}개의 근거 문장 {plan.sentences}개 (약 {plan.chars:,}자) · "
                     f"요청 {len(plan.requests)}번")
    else:
        lines.append(f"보낼 내용: 문서 본문 문단 {plan.paragraphs}개 · 문장 {plan.sentences}개 (약 {plan.chars:,}자) · "
                     f"요청 {len(plan.requests)}번")
    lines += [
        f"받는 곳: Anthropic API (api.anthropic.com) · 모델 {plan.model}",
        f"예상 비용: 약 ${format_cost(plan.cost_estimate)} (많아도 ${format_cost(plan.cost_max)}) — 본인 Anthropic 계정에 청구",
        "파일 이름·경로는 보내지 않습니다 ('문서 1'처럼 번호만). 실제로 보낼 글은 아래 '보낼 글 자세히 보기'에서 볼 수 있습니다.",
    ]
    return "\n".join(lines)


class ConfirmSendDialog(QDialog):
    """보내기 전 확인 창. 요약(분량·받는 곳·비용) + 실제로 보낼 글(펼쳐 보기). 기본 단추는 '보내지 않기'."""

    def __init__(self, parent: QWidget | None, plan: Any) -> None:
        super().__init__(parent)
        self.setWindowTitle("외부 API 전송 확인 — " + ("사실 추출" if plan.kind == "extract" else "판정"))
        self.setMinimumWidth(640)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.addWidget(label(send_summary(plan), "notice"))
        self.detail_btn = button("보낼 글 자세히 보기 ▾")
        self.detail_btn.setCheckable(True)
        v.addWidget(self.detail_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)                 # 일반 글자로만 (문서 속 HTML 이 해석되지 않게)
        self.detail.setPlainText("\n\n".join(f"── 요청 {i} ──\n{r.user}" for i, r in enumerate(plan.requests, 1)))
        self.detail.setMinimumHeight(260)
        self.detail.hide()
        v.addWidget(self.detail, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_btn = button("보내지 않기")
        self.send_btn = button("보내기", primary=True)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.send_btn)
        v.addLayout(row)
        self.detail_btn.toggled.connect(self._toggle)
        self.send_btn.clicked.connect(self.accept)
        self.cancel_btn.clicked.connect(self.reject)
        self.cancel_btn.setDefault(True)
        self.cancel_btn.setFocus()

    def _toggle(self, on: bool) -> None:
        self.detail.setVisible(on)
        self.detail_btn.setText("보낼 글 접기 ▴" if on else "보낼 글 자세히 보기 ▾")
        self.adjustSize()


def confirm_send(parent: QWidget, plan: Any) -> bool:
    """보내기 전 확인. '보내기'를 눌러야만 True."""
    return ConfirmSendDialog(parent, plan).exec() == QDialog.DialogCode.Accepted


# ---------------------------------------------------------------- 작업 스레드

class AnalysisThread(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, pack_id: str, files: list[tuple[str, Path]], characters: str, parent: QObject | None = None):
        super().__init__(parent)
        self.pack_id, self.files, self.characters = pack_id, files, characters

    def run(self) -> None:
        t0 = time.monotonic()
        try:
            out = run_analysis(self.pack_id, self.files, self.characters)
        except Exception as e:                      # 화면이 죽지 않게. 로그에는 종류만
            log_event("gui.analyze_error", level=logging.ERROR, kind=type(e).__name__)
            self.failed.emit(type(e).__name__)
            return
        log_event("gui.analyze_done", files=len(self.files), errors=len(out.errors),
                  ms=int((time.monotonic() - t0) * 1000))
        self.succeeded.emit(out)


class StepThread(QThread):
    """BYOK 한 단계(읽기 / Claude 추출 / Claude 판정)를 작업 스레드에서 돌린다. 단계 사이 전송 확인은 주 스레드에서."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, step: str, fn: Callable[[], Any], parent: QObject | None = None):
        super().__init__(parent)
        self.step, self.fn = step, fn

    def run(self) -> None:
        t0 = time.monotonic()
        try:
            result = self.fn()
        except Exception as e:                      # 로그·화면에는 종류만
            log_event("gui.byok_error", level=logging.ERROR, step=self.step, kind=type(e).__name__)
            self.failed.emit(type(e).__name__)
            return
        log_event("gui.byok_step", step=self.step, ms=int((time.monotonic() - t0) * 1000))
        self.succeeded.emit(result)


# ---------------------------------------------------------------- 화면 1: 새 분석

class FileList(QListWidget):
    """올릴 문서 목록. 끌어다 놓기도 된다. 이 화면 메모리에만 있고 저장하지 않는다."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setMinimumHeight(110)
        self.paths: list[Path] = []

    def add_paths(self, paths: list[str]) -> list[str]:
        """추가하고, 형식·크기 때문에 뺀 파일 이름 목록을 돌려준다."""
        rejected = []
        for p in map(Path, paths):
            if p.suffix.lower() not in (".txt", ".docx", ".pdf"):
                rejected.append(f"{p.name}: TXT, DOCX, PDF 파일만 열 수 있습니다. (HWP는 PDF나 DOCX로 변환해 주세요)")
                continue
            if p.is_file() and p.stat().st_size > DEFAULT_LIMITS.max_file_bytes:
                rejected.append(f"{p.name}: 파일이 너무 큽니다. 최대 "
                                f"{DEFAULT_LIMITS.max_file_bytes // (1024 * 1024)}MB까지 열 수 있습니다.")
                continue
            if p in self.paths:
                continue
            self.paths.append(p)
            item = QListWidgetItem(p.name)
            item.setToolTip(p.name)
            self.addItem(item)
        self.changed.emit()
        return rejected

    def remove_selected(self) -> None:
        for item in self.selectedItems():
            i = self.row(item)
            self.takeItem(i)
            del self.paths[i]
        self.changed.emit()

    def clear_all(self) -> None:
        self.clear()
        self.paths = []
        self.changed.emit()

    def dragEnterEvent(self, e) -> None:          # noqa: N802 (Qt 이름)
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:           # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:               # noqa: N802
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        rejected = self.add_paths(paths)
        if rejected:
            QMessageBox.warning(self, "열 수 없는 파일", "\n".join(rejected))
        e.acceptProposedAction()


class NewPage(QWidget):
    start = Signal(str, list, str, str)     # pack_id, [(이름, 경로)], 등장인물, 분석 방식(local/judge/extract)

    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.window_ = window
        self._has_key: bool | None = None       # BYOK 를 고를 때만 keyring 을 본다
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        v = QVBoxLayout(body)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(10)
        v.addWidget(label("새 분석", "h1"))
        self.mode_notice = label(f"🔒 {LOCAL_MODE_NOTICE}", "notice")
        v.addWidget(self.mode_notice)

        v.addWidget(label("문서 유형", "h2"))
        self.doc_type = QComboBox()
        for k, t in DOC_TYPES.items():
            self.doc_type.addItem(t, k)
        v.addWidget(self.doc_type)
        self.unready = label("이 문서 유형은 다음 단계에서 지원할 예정입니다. 지금은 자소서·이력서와 소설만 분석할 수 있습니다.",
                             "notice")
        v.addWidget(self.unready)
        self.pack_notices = label("", "caption")
        v.addWidget(self.pack_notices)

        v.addWidget(label("분석 방식", "h2"))
        self.engine_group = QButtonGroup(self)
        self.engine_buttons: dict[str, QRadioButton] = {}
        for key, text in ENGINES.items():
            r = QRadioButton(text)
            self.engine_group.addButton(r)
            self.engine_buttons[key] = r
            v.addWidget(r)
        self.engine = self.engine_buttons["local"]
        self.engine.setChecked(True)
        self.key_box = QFrame()
        kv = QVBoxLayout(self.key_box)
        kv.setContentsMargins(24, 0, 0, 0)
        krow = QHBoxLayout()
        self.key_status = label("")
        self.key_btn = button("API 키 입력…")
        self.key_del_btn = button("키 지우기")
        krow.addWidget(self.key_status, 1)
        krow.addWidget(self.key_btn)
        krow.addWidget(self.key_del_btn)
        kv.addLayout(krow)
        kv.addWidget(label(BYOK_HELP, "caption"))
        v.addWidget(self.key_box)

        v.addWidget(label("문서 불러오기 (TXT · DOCX · PDF, 여러 개 가능 — 문서 사이의 불일치도 찾습니다)", "h2"))
        self.files = FileList()
        v.addWidget(self.files)
        row = QHBoxLayout()
        self.add_btn = button("파일 추가…")
        self.remove_btn = button("선택 빼기")
        self.clear_btn = button("모두 빼기")
        for b in (self.add_btn, self.remove_btn, self.clear_btn):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        v.addWidget(label("HWP는 PDF나 DOCX로 변환해서 올려 주세요. 파일 하나당 최대 20MB. 창에 끌어다 놓아도 됩니다.",
                          "caption"))

        self.char_title = label("등장인물 (선택) — 한 줄에 한 명, 별칭은 쉼표로", "h2")
        v.addWidget(self.char_title)
        self.characters = QPlainTextEdit()
        self.characters.setPlaceholderText("김민수, 민수, 민수 씨\n지은")
        self.characters.setFixedHeight(90)
        self.characters.setToolTip("입력하지 않아도 이름을 자동으로 찾지만, 흔한 낱말과 같은 이름(예: 노을)은 놓칠 수 있습니다. "
                                   "입력한 내용은 이 화면에서만 쓰고 저장하지 않습니다.")
        v.addWidget(self.characters)

        row2 = QHBoxLayout()
        self.start_btn = button("분석 시작", primary=True)
        self.sample_btn = button("샘플 문서로 체험하기")
        row2.addWidget(self.start_btn, 1)
        row2.addWidget(self.sample_btn, 1)
        v.addLayout(row2)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)          # 진행 정도를 모를 때 움직이는 막대
        self.progress.setTextVisible(False)
        self.status = label("", "caption")
        v.addWidget(self.progress)
        v.addWidget(self.status)
        v.addStretch(1)

        self.doc_type.currentIndexChanged.connect(self.refresh)
        self.files.changed.connect(self.refresh)
        self.add_btn.clicked.connect(self._add_files)
        self.remove_btn.clicked.connect(self.files.remove_selected)
        self.clear_btn.clicked.connect(self.files.clear_all)
        self.start_btn.clicked.connect(self._start_uploads)
        self.sample_btn.clicked.connect(self._start_samples)
        self.engine_group.buttonToggled.connect(self._engine_changed)
        self.key_btn.clicked.connect(self._enter_key)
        self.key_del_btn.clicked.connect(self._delete_key)
        self.set_busy(False)

    def pack_id(self) -> str:
        return self.doc_type.currentData()

    def mode(self) -> str:
        return next(k for k, b in self.engine_buttons.items() if b.isChecked())

    # ------------------------------------------------------------ BYOK 키

    def _engine_changed(self, _button=None, checked: bool = True) -> None:
        if not checked:
            return
        if self.mode() != "local" and self._has_key is None:
            self._check_key()
        self.refresh()

    def _check_key(self) -> None:
        from edit_document.keystore import has_api_key

        self._has_key = has_api_key()

    def _enter_key(self) -> bool:
        """키를 받아 keyring 에 저장한다. 저장했으면 True."""
        from edit_document.keystore import KeyStoreError, save_api_key

        key = self.window_.ask_api_key(self)
        if not key:
            return False
        try:
            save_api_key(key)
        except KeyStoreError as e:              # 고정 문장 (키를 담지 않음)
            QMessageBox.warning(self, "API 키", str(e))
            return False
        finally:
            del key
        self._has_key = True
        self.refresh()
        return True

    def _delete_key(self) -> None:
        from edit_document.keystore import KeyStoreError, delete_api_key

        try:
            delete_api_key()
        except KeyStoreError as e:
            QMessageBox.warning(self, "API 키", str(e))
        self._check_key()
        self.refresh()

    def refresh(self) -> None:
        pid = self.pack_id()
        ready = pid in READY
        busy = self.progress.isVisible()
        byok = self.mode() != "local"
        self.mode_notice.setText(BYOK_NOTICE if byok else f"🔒 {LOCAL_MODE_NOTICE}")
        self.key_box.setVisible(byok)
        if byok:
            self.key_status.setText("API 키: 저장됨 (Windows 자격 증명 관리자)" if self._has_key
                                    else "API 키: 없음 — 분석을 시작하면 입력 창이 열립니다")
        self.key_btn.setText("API 키 바꾸기…" if self._has_key else "API 키 입력…")
        self.key_del_btn.setEnabled(bool(self._has_key) and not busy)
        self.key_btn.setEnabled(not busy)
        for b in self.engine_buttons.values():
            b.setEnabled(not busy)
        self.unready.setVisible(not ready)
        self.pack_notices.setText("\n".join(f"ℹ️ {n}" for n in builtin_pack(pid).notices) if ready else "")
        self.pack_notices.setVisible(bool(self.pack_notices.text()))
        novel = pid == "novel"
        self.char_title.setVisible(novel)
        self.characters.setVisible(novel)
        self.start_btn.setEnabled(ready and bool(self.files.paths) and not busy)
        self.sample_btn.setEnabled(ready and not busy)
        self.sample_btn.setToolTip(SAMPLE_HELP.get(pid, ""))
        for b in (self.add_btn, self.remove_btn, self.clear_btn):
            b.setEnabled(not busy)

    def set_busy(self, busy: bool, text: str = "") -> None:
        self.progress.setVisible(busy)
        self.status.setText(text)
        self.doc_type.setEnabled(not busy)
        self.refresh()

    def _add_files(self) -> None:
        rejected = self.files.add_paths(self.window_.ask_open_paths(self))
        if rejected:
            QMessageBox.warning(self, "열 수 없는 파일", "\n".join(rejected))

    def _ready_to_start(self) -> bool:
        """BYOK 인데 키가 없으면 먼저 입력받는다."""
        if self.mode() == "local":
            return True
        self._check_key()
        return bool(self._has_key) or self._enter_key()

    def _start_uploads(self) -> None:
        if not self._ready_to_start():
            return
        chars = self.characters.toPlainText() if self.pack_id() == "novel" else ""
        self.start.emit(self.pack_id(), [(p.name, p) for p in self.files.paths], chars, self.mode())

    def _start_samples(self) -> None:
        if not self._ready_to_start():
            return
        pid = self.pack_id()
        self.start.emit(pid, [(p.name, p) for p in sample_files(pid)], sample_characters(pid), self.mode())


# ---------------------------------------------------------------- 화면 2: 모순 리포트

class FindingCard(QFrame):
    def __init__(self, page: "ReportPage", report: dict, f: dict) -> None:
        super().__init__()
        self.setObjectName("card")
        self.finding = f
        fb: FeedbackLog = page.window_.feedback
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)

        head = QHBoxLayout()
        color = C[f["band"]] if f["label"] == "contradiction" else C["low"]
        badge = label(f"{LABEL_TEXT[f['label']]} · 신뢰도 {BAND_TEXT[f['band']]}")
        badge.setStyleSheet(f"background:{color}; color:#FFFFFF; border-radius:9px; padding:2px 10px; font-weight:600;")
        badge.setWordWrap(False)
        head.addWidget(badge)
        if f["cross_document"]:
            tag = label("문서 간")
            tag.setStyleSheet(f"border:1px solid {C['low']}; border-radius:6px; padding:1px 8px;")
            head.addWidget(tag)
        if f.get("judge") == "claude":
            tag = label("Claude 판정")
            tag.setStyleSheet(f"border:1px solid {C['accent']}; color:{C['accent']}; border-radius:6px; padding:1px 8px;")
            head.addWidget(tag)
        head.addStretch(1)
        v.addLayout(head)

        title = f"{f['id']}. {f['subject']} · {f['attribute_label']}" + (f" · {f['qualifier']}" if f["qualifier"] else "")
        t = label(title)
        t.setStyleSheet("font-size: 12pt; font-weight: 700;")
        v.addWidget(t)
        v.addWidget(label(f["reason"]))

        sides = QHBoxLayout()
        self.evidence = []
        for side in ("a", "b"):
            ev = label(evidence_html(f[side]), "evidence", rich=True)
            ev.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            ev.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            ev.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            sides.addWidget(ev, 1)
            self.evidence.append(ev)
        v.addLayout(sides)

        row = QHBoxLayout()
        self.real_btn = button("실제 모순")
        self.fp_btn = button("오탐")
        self.facts_btn = button("추출 정보 보기")
        self.saved = label("", "caption")
        for b in (self.real_btn, self.fp_btn, self.facts_btn):
            row.addWidget(b)
        row.addWidget(self.saved, 1)
        v.addLayout(row)

        def record(verdict: str) -> None:
            fb.record(report, f, verdict)
            self.show_verdict(verdict)
            page.feedback_changed()

        self.real_btn.clicked.connect(lambda: record("real"))
        self.fp_btn.clicked.connect(lambda: record("false_positive"))
        self.facts_btn.clicked.connect(lambda: page.window_.show_facts(f["subject"]))
        self.show_verdict(fb.verdict_of(f["key"]))

    def show_verdict(self, verdict: str | None) -> None:
        set_selected(self.real_btn, verdict == "real")
        set_selected(self.fp_btn, verdict == "false_positive")
        self.saved.setText(f"판정 저장됨: {'실제 모순' if verdict == 'real' else '오탐'}" if verdict else "")


class ReportPage(QWidget):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.window_ = window
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        self.v = QVBoxLayout(body)
        self.v.setContentsMargins(28, 24, 28, 24)
        self.v.setSpacing(10)
        self.cards: list[FindingCard] = []

        self.show_changes = QCheckBox("변화로 판단·보류 항목도 보기")
        self.show_changes.toggled.connect(self.render_findings)
        self.confirm = QCheckBox(EXPORT_WARNING)
        self.stats_btn = button("통계 파일 내보내기")
        self.export_btn = button("리포트 내보내기", primary=True)
        self.confirm.toggled.connect(lambda on: self.export_btn.setEnabled(on))
        self.stats_btn.clicked.connect(self.export_stats)
        self.export_btn.clicked.connect(self.export_report)
        self.findings_box = QVBoxLayout()
        self.render()

    # 처음부터 다시 그린다 (새 분석 결과가 왔을 때)
    def render(self) -> None:
        for w in (self.show_changes, self.confirm, self.stats_btn, self.export_btn):
            w.setParent(None)
        clear_layout(self.v)
        self.findings_box = QVBoxLayout()
        self.cards = []
        v = self.v
        v.addWidget(label("모순 리포트", "h1"))
        out = self.window_.output
        if out is None:
            v.addWidget(label("아직 분석한 문서가 없습니다.", "notice"))
            b = button("새 분석으로")
            b.clicked.connect(lambda: self.window_.go("new"))
            v.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
            v.addStretch(1)
            return
        report = out.report
        for e in out.errors:
            v.addWidget(label(e, "error"))
        if out.byok:
            for text in byok_summary_lines(out.byok):
                v.addWidget(label(text, "notice"))
            for text in byok_error_lines(out.byok):
                v.addWidget(label(text, "error"))
        for n in report["pack"]["notices"]:
            v.addWidget(label(n, "legal"))

        s = report["summary"]
        b = s["contradictions_by_band"]
        docs = ", ".join(d["label"] + (REFERENCE_MARK if d.get("reference") else "") for d in report["documents"])
        v.addWidget(label(f"{report['pack']['name']} · 문서 {s['documents']}개 ({docs}) · 추출한 사실 {s['facts']}개 · "
                          f"비교한 후보 {s['candidates']}쌍", "caption"))
        if any(d.get("reference") for d in report["documents"]):
            v.addWidget(label("(설정) 표시 문서는 설정·세계관 문서로 보고, 올린 순서와 상관없이 원고보다 먼저 읽었습니다 "
                              "(나이·시간 흐름 비교의 기준).", "caption"))
        grid = QGridLayout()
        self.metrics = [("모순 · 신뢰도 높음", b["high"], C["high"]), ("모순 · 신뢰도 중간", b["medium"], C["medium"]),
                        ("확인 필요 (낮음)", b["low"], C["low"]), ("변화로 판단 · 보류", s["changes"] + s["unknown"], C["low"])]
        for i, (t, n, color) in enumerate(self.metrics):
            grid.addWidget(metric_card(t, n, color), 0, i)
        v.addLayout(grid)
        v.addWidget(self.show_changes)
        v.addLayout(self.findings_box)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        v.addWidget(line)
        v.addWidget(label("내보내기", "h2"))
        v.addWidget(label("통계 파일 — 문서 내용 없이 문서 유형·모순 유형·판정·앱 버전만 담깁니다."))
        v.addWidget(self.stats_btn, 0, Qt.AlignmentFlag.AlignLeft)
        v.addWidget(label("리포트(JSON)"))
        self.confirm.setChecked(False)
        self.export_btn.setEnabled(False)
        v.addWidget(self.confirm)
        v.addWidget(self.export_btn, 0, Qt.AlignmentFlag.AlignLeft)
        v.addStretch(1)
        self.render_findings()
        self.feedback_changed()

    def visible_findings(self) -> list[dict]:
        out = self.window_.output
        if out is None:
            return []
        bands = SENSITIVITY[self.window_.sensitivity.currentText()]
        attrs = self.window_.selected_attributes()
        shown = [f for f in out.report["findings"]
                 if (f["label"] != "contradiction" or f["band"] in bands) and (not attrs or f["attribute"] in attrs)]
        if not self.show_changes.isChecked():
            shown = [f for f in shown if f["label"] == "contradiction"]
        return shown

    def render_findings(self) -> None:
        out = self.window_.output
        if out is None:
            return
        clear_layout(self.findings_box)
        self.cards = []
        shown = self.visible_findings()
        if not out.report["findings"]:
            self.findings_box.addWidget(label("✔ 일치 — 서로 다르게 적힌 내용을 찾지 못했습니다.", "ok"))
        elif not shown:
            self.findings_box.addWidget(label("현재 민감도·탐지 유형 설정으로 보이는 항목이 없습니다. 왼쪽 설정을 바꿔 보세요.",
                                              "notice"))
        for f in shown:
            card = FindingCard(self, out.report, f)
            self.cards.append(card)
            self.findings_box.addWidget(card)

    def feedback_changed(self) -> None:
        n = len(self.window_.feedback)
        self.stats_btn.setText(f"통계 파일 내보내기 (판정 {n}건)")
        self.stats_btn.setEnabled(n > 0)

    def export_stats(self) -> None:
        path = self.window_.ask_save_path(self, f"edit_document_stats_{date.today():%Y%m%d}.json")
        if path:
            self.window_.write_file(path, self.window_.feedback.export_stats_json(), "통계 파일을 저장했습니다.")

    def export_report(self) -> None:
        if not self.confirm.isChecked() or self.window_.output is None:      # 확인 전에는 내보내지 않는다
            return
        path = self.window_.ask_save_path(self, "edit_document_report.json")
        if path:
            self.window_.write_file(path, to_json(self.window_.output.report),
                                    "리포트를 저장했습니다. 원문 근거 문장이 포함되어 있으니 공유할 때 주의하세요.")


# ---------------------------------------------------------------- 화면 3: 추출 정보

def byok_summary_lines(b: dict) -> list[str]:
    """BYOK 결과 요약 (개수·토큰·비용만)."""
    from edit_document.claude import format_cost

    lines = [f"🤖 Claude 고급 분석 ({BYOK_MODES[b['mode']]}) · 모델 {b['model']} · 요청 {b['requests']}번"
             + (f" (실패 {b['failed_requests']}번)" if b["failed_requests"] else "")
             + f" · 토큰 입력 {b['input_tokens']:,} / 출력 {b['output_tokens']:,}"
             + (f" · 비용 약 ${format_cost(b['cost'])}" if b["requests"] else "")]
    judged = b["judged_by_claude"] + b["judged_by_rules"]
    if judged:
        lines.append(f"판정: 후보 {judged}쌍 중 Claude {b['judged_by_claude']}쌍"
                     + (f", 규칙 판정으로 대신한 쌍 {b['judged_by_rules']}개 (응답이 없거나 형식이 맞지 않음)"
                        if b["judged_by_rules"] else ""))
    else:
        lines.append("비교할 후보가 없어 판정 요청을 보내지 않았습니다.")
    if b["mode"] == "extract":
        lines.append(f"추출: Claude가 뽑은 사실 {b['facts_by_claude']}개"
                     + (f", 규칙 추출로 대신한 묶음 {b['chunks_by_rules']}개" if b["chunks_by_rules"] else ""))
    return lines


def byok_error_lines(b: dict) -> list[str]:
    out = []
    for kind, n in sorted(b.get("errors", {}).items()):
        out.append(f"{BYOK_ERROR_TEXT.get(kind, '요청에 실패했습니다.')} (오류 종류: {kind}, {n}번)")
    return out


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setWordWrap(True)
    t.setTextElideMode(Qt.TextElideMode.ElideNone)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)        # 마지막 칸(적힌 값·근거 문장)이 남는 폭을 쓴다
    t.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    return t


def _fill(table: QTableWidget, rows: list[list[str]], status_col: int | None = 0) -> None:
    table.setRowCount(len(rows))
    for r, values in enumerate(rows):
        for c, value in enumerate(values):
            item = QTableWidgetItem(str(value))           # 표 칸은 일반 글자
            if c == status_col:
                item.setForeground(QColor(STATUS_COLOR.get(value, C["text"])))
                f = QFont()
                f.setBold(True)
                item.setFont(f)
            table.setItem(r, c, item)


class FactsPage(QWidget):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.window_ = window
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(10)
        v.addWidget(label("추출 정보", "h1"))
        self.empty = label("추출한 정보가 없습니다. 먼저 문서를 분석해 주세요.", "notice")
        v.addWidget(self.empty)
        self.body = QWidget()
        b = QVBoxLayout(self.body)
        b.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(label("대상"))
        self.subject = QComboBox()
        self.subject.setMinimumWidth(240)
        row.addWidget(self.subject)
        row.addStretch(1)
        b.addLayout(row)
        self.metrics = QHBoxLayout()
        b.addLayout(self.metrics)
        b.addWidget(label("항목별", "h2"))
        self.items = _table(["상태", "항목", "측정 대상", "등장 횟수", "적힌 값"])
        b.addWidget(self.items, 1)
        b.addWidget(label("등장 위치 타임라인", "h2"))
        b.addWidget(label("(설정) 표시 문서는 설정·세계관 문서로, 원고보다 먼저 읽습니다.", "caption"))
        self.timeline = _table(["상태", "위치", "항목", "측정 대상", "값", "추출 신뢰도", "근거 문장"])
        b.addWidget(self.timeline, 2)
        v.addWidget(self.body, 1)
        self.subject.currentTextChanged.connect(self.show_subject)
        self.render()

    def render(self, subject: str | None = None) -> None:
        out = self.window_.output
        has = bool(out and out.facts)
        self.empty.setVisible(not has)
        self.body.setVisible(has)
        if not has:
            return
        subjects = sorted({f["subject"] for f in out.facts})
        current = subject if subject in subjects else (self.subject.currentText()
                                                        if self.subject.currentText() in subjects else subjects[0])
        self.subject.blockSignals(True)
        self.subject.clear()
        self.subject.addItems(subjects)
        self.subject.setCurrentText(current)
        self.subject.blockSignals(False)
        self.show_subject(current)

    def show_subject(self, subject: str) -> None:
        out = self.window_.output
        if not out or not subject:
            return
        view = subject_view(out.facts, out.report, subject)
        clear_layout(self.metrics)
        for t, n, color in (("추출한 사실", view["facts"], C["text"]), ("항목", len(view["items"]), C["text"]),
                            ("충돌 항목", view["conflicts"], C["high"] if view["conflicts"] else C["text"])):
            self.metrics.addWidget(metric_card(t, n, color))
        self.metrics.addStretch(1)
        _fill(self.items, [[i["status"], i["attribute_label"], i["qualifier"], str(i["count"]), i["values"]]
                           for i in view["items"]])
        _fill(self.timeline, [[r["status"], r["where"], r["attribute_label"], r["qualifier"], r["value"], r["band"],
                               r["evidence"]] for r in view["timeline"]])


# ---------------------------------------------------------------- 창

class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("문서 일관성 검사기")
        self.resize(1200, 820)
        self.output: AnalysisOutput | None = None
        self.feedback = FeedbackLog()
        self.thread: QThread | None = None
        self.byok_run: ByokRun | None = None
        # 대화상자 (테스트에서 바꿔 끼울 수 있게 속성으로 둔다)
        self.ask_open_paths: Callable[[QWidget], list[str]] = ask_open_paths
        self.ask_save_path: Callable[[QWidget, str], str | None] = ask_save_path
        self.ask_api_key: Callable[[QWidget], str | None] = ask_api_key
        self.confirm_send: Callable[[QWidget, Any], bool] = confirm_send
        self.byok_client_factory: Callable[[], Any] = keyring_client_factory

        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self._sidebar())
        self.stack = QStackedWidget()
        h.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        self.new_page = NewPage(self)
        self.report_page = ReportPage(self)
        self.facts_page = FactsPage(self)
        self.pages = {"new": self.new_page, "report": self.report_page, "facts": self.facts_page}
        for p in self.pages.values():
            self.stack.addWidget(p)
        self.new_page.start.connect(self.start_analysis)
        self.go("new")

    def _sidebar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(250)
        v = QVBoxLayout(side)
        v.setContentsMargins(16, 20, 16, 16)
        t = label("📖 문서 일관성 검사기")
        t.setStyleSheet("font-size: 13pt; font-weight: 700;")
        v.addWidget(t)
        v.addWidget(label(f"v{__version__}", "caption"))
        v.addSpacing(8)
        self.nav = QButtonGroup(self)
        self.nav_buttons: dict[str, QPushButton] = {}
        for key, text in PAGES.items():
            b = button(text)
            b.setCheckable(True)
            self.nav.addButton(b)
            self.nav_buttons[key] = b
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            v.addWidget(b)
        v.addSpacing(12)
        v.addWidget(label("보기 설정", "h2"))
        v.addWidget(label("민감도"))
        self.sensitivity = QComboBox()
        self.sensitivity.addItems(list(SENSITIVITY))
        self.sensitivity.setToolTip("신뢰도가 낮은 항목은 '낮음(확인 필요)'로 따로 표시합니다.")
        v.addWidget(self.sensitivity)
        v.addWidget(label("탐지 유형 (아무것도 고르지 않으면 전체)"))
        self.attr_filter = QListWidget()
        self.attr_filter.setMaximumHeight(170)
        v.addWidget(self.attr_filter)
        v.addStretch(1)
        self.reset_btn = button("처음부터 다시")
        v.addWidget(self.reset_btn)
        v.addWidget(label("결과는 이 창을 닫으면 사라집니다. 문서는 저장하지 않습니다.", "caption"))
        self.sensitivity.currentIndexChanged.connect(lambda _: self.report_page.render_findings())
        self.attr_filter.itemChanged.connect(lambda _: self.report_page.render_findings())
        self.reset_btn.clicked.connect(self.reset)
        self._fill_attr_filter("resume")
        return side

    def _fill_attr_filter(self, pack_id: str) -> None:
        pack = builtin_pack(pack_id)
        self.attr_filter.blockSignals(True)
        self.attr_filter.clear()
        for a in pack.attributes:
            if a.timeline:
                continue
            item = QListWidgetItem(a.label)
            item.setData(Qt.ItemDataRole.UserRole, a.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.attr_filter.addItem(item)
        self.attr_filter.blockSignals(False)

    def selected_attributes(self) -> set[str]:
        return {self.attr_filter.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.attr_filter.count())
                if self.attr_filter.item(i).checkState() == Qt.CheckState.Checked}

    # ------------------------------------------------------------ 이동

    def go(self, page: str) -> None:
        self.stack.setCurrentWidget(self.pages[page])
        self.nav_buttons[page].setChecked(True)

    def show_facts(self, subject: str) -> None:
        self.facts_page.render(subject)
        self.go("facts")

    def current_page(self) -> str:
        return next(k for k, p in self.pages.items() if p is self.stack.currentWidget())

    # ------------------------------------------------------------ 분석

    def start_analysis(self, pack_id: str, files: list, characters: str, mode: str = "local") -> None:
        if self.is_busy():
            return
        if mode != "local":
            self._start_byok(pack_id, files, characters, mode)
            return
        self.new_page.set_busy(True, f"분석 중… 문서 {len(files)}개 (이 PC에서 처리합니다)")
        self.thread = AnalysisThread(pack_id, files, characters, self)
        self.thread.succeeded.connect(self._done)
        self.thread.failed.connect(self._failed)
        self.thread.finished.connect(lambda: self.new_page.set_busy(False))
        self.thread.start()

    def is_busy(self) -> bool:
        return self.byok_run is not None or (self.thread is not None and self.thread.isRunning())

    # ------------------------------------------------------------ BYOK (8단계): 읽기 → [확인] 추출 → [확인] 판정

    def _start_byok(self, pack_id: str, files: list, characters: str, mode: str) -> None:
        log_event("gui.byok_start", mode=mode, files=len(files))
        try:
            self.byok_run = ByokRun(pack_id, files, characters, mode, self.byok_client_factory)
        except Exception as e:
            log_event("gui.byok_error", level=logging.ERROR, step="start", kind=type(e).__name__)
            self._failed(type(e).__name__)
            return
        run = self.byok_run
        self._byok_step("prepare", run.prepare, self._byok_plan,
                        f"문서 {len(files)}개 읽는 중… (아직 아무것도 보내지 않았습니다)")

    def _byok_step(self, step: str, fn: Callable[[], Any], on_ok: Callable[[Any], None], text: str) -> None:
        self.new_page.set_busy(True, text)
        t = StepThread(step, fn, self)
        t.succeeded.connect(on_ok)
        t.failed.connect(self._byok_failed)
        t.finished.connect(self._byok_idle)
        self.thread = t
        t.start()

    def _byok_idle(self) -> None:
        if self.byok_run is None:
            self.new_page.set_busy(False, self.new_page.status.text())

    def _byok_plan(self, plan: Any) -> None:
        run = self.byok_run
        if run is None:
            return
        if plan is None:                                     # 비교할 후보가 없다 → 보낼 것 없음
            self._byok_step("finish", lambda: run.finish(None), self._byok_done, "결과 정리 중…")
            return
        sent_before = plan.kind == "judge" and run.mode == "extract"
        if not self.confirm_send(self, plan):
            log_event("gui.byok_cancel", kind=plan.kind)
            self._byok_close()
            self.new_page.set_busy(False, "전송을 취소했습니다. "
                                   + ("판정 요청은 보내지 않았습니다." if sent_before else "아무것도 보내지 않았습니다."))
            return
        log_event("gui.byok_confirm", kind=plan.kind, requests=len(plan.requests))
        if plan.kind == "extract":
            self._byok_step("extract", lambda: run.send_extraction(plan), self._byok_plan,
                            f"Claude로 사실 추출 중… (요청 {len(plan.requests)}번)")
        else:
            self._byok_step("judge", lambda: run.finish(plan), self._byok_done,
                            f"Claude로 판정 중… (요청 {len(plan.requests)}번)")

    def _byok_done(self, out: AnalysisOutput) -> None:
        self._byok_close()
        self.new_page.set_busy(False)
        self._done(out)
        if out.byok and out.byok.get("errors"):
            QMessageBox.warning(self, "Claude 요청 일부 실패",
                                "\n".join(byok_error_lines(out.byok))
                                + "\n\n실패한 부분은 무료 로컬 모드(규칙) 결과로 채웠습니다.")

    def _byok_failed(self, kind: str) -> None:
        self._byok_close()
        self.new_page.set_busy(False)
        if kind in BYOK_ERROR_TEXT:
            QMessageBox.critical(self, "분석 실패", f"{BYOK_ERROR_TEXT[kind]} (오류 종류: {kind})")
        else:
            self._failed(kind)

    def _byok_close(self) -> None:
        run, self.byok_run = self.byok_run, None
        if run is not None:
            run.close()                                       # 세션(메모리 DB)·클라이언트를 닫는다

    def _done(self, out: AnalysisOutput) -> None:
        self.output = out
        self.feedback = FeedbackLog()
        self._fill_attr_filter(out.report["pack"]["id"])
        self.report_page.render()
        self.facts_page.render()
        self.go("report")

    def _failed(self, kind: str) -> None:
        QMessageBox.critical(self, "분석 실패", f"분석 중 오류가 발생했습니다. (오류 종류: {kind})\n"
                                               "문서 내용은 기록하지 않았습니다. 다시 시도해 주세요.")

    def reset(self) -> None:
        if self.is_busy():
            return
        self.output = None
        self.feedback = FeedbackLog()
        self.new_page.files.clear_all()
        self.new_page.characters.clear()
        self.report_page.render()
        self.facts_page.render()
        self.go("new")

    # ------------------------------------------------------------ 저장 (사용자가 고른 곳에만)

    def write_file(self, path: str, content: str, done_message: str) -> None:
        try:
            Path(path).write_text(content, encoding="utf-8")
        except OSError as e:
            log_event("gui.export_error", level=logging.WARNING, kind=type(e).__name__)
            QMessageBox.warning(self, "저장 실패", "파일을 저장하지 못했습니다. 다른 위치를 골라 주세요.")
            return
        log_event("gui.export_done", chars=len(content))
        QMessageBox.information(self, "저장함", done_message)

    def closeEvent(self, e) -> None:              # noqa: N802
        if self.thread is not None:
            self.thread.wait()                    # 분석 중이면 끝날 때까지 기다린 뒤 닫는다 (읽기는 60초 제한)
        self._byok_close()
        super().closeEvent(e)


# ---------------------------------------------------------------- 시작

_QT_KIND = {QtMsgType.QtDebugMsg: "debug", QtMsgType.QtInfoMsg: "info", QtMsgType.QtWarningMsg: "warning",
            QtMsgType.QtCriticalMsg: "critical", QtMsgType.QtFatalMsg: "fatal"}


def _qt_message(kind: QtMsgType, context: Any, message: str) -> None:
    """Qt 내부 메시지에는 경로가 섞일 수 있어 종류만 남긴다."""
    log_event("qt.message", level=logging.DEBUG, kind=_QT_KIND.get(kind, "other"))


def make_app(argv: list[str] | None = None) -> QApplication:
    qInstallMessageHandler(_qt_message)
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv[:1])
    app.setApplicationName("문서 일관성 검사기")
    app.setStyle("Fusion")                    # 스타일시트와 함께 쓸 때 체크 상자 등이 Windows 판마다 다르게 그려지지 않게
    app.setStyleSheet(STYLE)
    return app


def run_gui() -> int:
    app = make_app()
    w = MainWindow()
    w.show()
    return app.exec()
