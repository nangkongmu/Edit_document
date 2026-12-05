"""7단계 완료 기준: PySide6 최종 화면에서 전체 흐름 동작 (화면 없이 offscreen 으로).

새 분석(샘플) → 모순 리포트(요약 카드·근거 두 개·피드백·내보내기 확인) → 추출 정보(대상별 항목·타임라인·(설정) 표시).
분석이 작업 스레드에서 도는지, 파일 대화상자가 경로 기록을 남기지 않는지도 확인한다.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

APP_DIR = Path(__file__).parent.parent / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import analysis  # noqa: E402
import qt_app  # noqa: E402
from PySide6.QtCore import QSettings, Qt  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return qt_app.make_app([])


@pytest.fixture(autouse=True)
def no_modal_boxes(monkeypatch):
    """안내 대화상자는 테스트에서 띄우지 않고 기록만 한다 (모달이면 테스트가 멈춘다)."""
    shown: list[tuple[str, str]] = []
    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(qt_app.QMessageBox, kind,
                            lambda parent, title, text, *a, _k=kind, **kw: shown.append((_k, text)))
    return shown


@pytest.fixture
def win(qapp):
    w = qt_app.MainWindow()
    w.show()
    yield w
    w.close()
    w.deleteLater()
    qapp.processEvents()


def wait_done(qapp, w, timeout=120):
    t0 = time.monotonic()
    while w.is_busy():
        qapp.processEvents()
        time.sleep(0.01)
        assert time.monotonic() - t0 < timeout
    qapp.processEvents()


def run_samples(qapp, w, pack_id="resume"):
    w.new_page.doc_type.setCurrentIndex(w.new_page.doc_type.findData(pack_id))
    w.new_page.sample_btn.click()
    wait_done(qapp, w)
    assert w.output is not None


# ---------------------------------------------------------------- 흐름

def test_full_flow_with_samples(qapp, win, tmp_path):
    w = win
    texts = " ".join(l.text() for l in w.new_page.findChildren(qt_app.QLabel))
    assert "문서는 이 PC에서 처리됩니다" in texts
    assert not w.new_page.start_btn.isEnabled()                    # 파일이 없으면 시작 버튼 꺼짐

    run_samples(qapp, w)
    assert w.current_page() == "report"
    page = w.report_page
    report = w.output.report
    assert report["summary"]["contradictions"] >= 5
    titles = [t for t, _, _ in page.metrics]
    assert titles == ["모순 · 신뢰도 높음", "모순 · 신뢰도 중간", "확인 필요 (낮음)", "변화로 판단 · 보류"]
    assert len(page.cards) == report["summary"]["contradictions"]
    card = page.cards[0]
    assert len(card.evidence) == 2                                 # 근거 문장 두 개 나란히
    assert card.finding["a"]["where"] in card.evidence[0].text()

    # 피드백 → 통계 파일
    assert not page.stats_btn.isEnabled()
    page.cards[0].real_btn.click()
    page.cards[1].fp_btn.click()
    assert w.feedback.verdict_of(page.cards[0].finding["key"]) == "real"
    assert w.feedback.verdict_of(page.cards[1].finding["key"]) == "false_positive"
    assert "판정 2건" in page.stats_btn.text() and page.stats_btn.isEnabled()
    stats_path = tmp_path / "stats.json"
    w.ask_save_path = lambda parent, suggested: str(stats_path)
    page.stats_btn.click()
    qapp.processEvents()
    stats = stats_path.read_text(encoding="utf-8")
    assert json.loads(stats)["total"] == 2
    assert card.finding["subject"] not in stats and card.finding["a"]["evidence"] not in stats

    # 변화·보류 보기
    page.show_changes.setChecked(True)
    assert len(page.cards) == len(report["findings"])
    page.show_changes.setChecked(False)

    # 리포트 → 추출 정보
    first = page.cards[0].finding
    page.cards[0].facts_btn.click()
    assert w.current_page() == "facts"
    assert w.facts_page.subject.currentText() == first["subject"]
    assert w.facts_page.items.rowCount() >= 1 and w.facts_page.timeline.rowCount() >= 2
    statuses = {w.facts_page.items.item(r, 0).text() for r in range(w.facts_page.items.rowCount())}
    assert analysis.STATUS_CONFLICT in statuses


def test_report_export_needs_confirmation(qapp, win, tmp_path, monkeypatch):
    w = win
    run_samples(qapp, w)
    page = w.report_page
    assert qt_app.EXPORT_WARNING == "원문 근거 문장이 포함됩니다. 확인했습니다."
    assert page.confirm.text() == qt_app.EXPORT_WARNING and not page.confirm.isChecked()
    assert not page.export_btn.isEnabled()
    asked = []
    out = tmp_path / "report.json"
    w.ask_save_path = lambda parent, suggested: asked.append(suggested) or str(out)
    page.export_report()                                             # 확인 전에는 직접 불러도 아무것도 하지 않는다
    assert not asked and not out.exists()
    page.confirm.setChecked(True)
    assert page.export_btn.isEnabled()
    page.export_btn.click()
    assert json.loads(out.read_text(encoding="utf-8"))["summary"] == w.output.report["summary"]

    run_samples(qapp, w)                                             # 새 분석이면 확인을 다시 받는다
    assert not w.report_page.confirm.isChecked() and not w.report_page.export_btn.isEnabled()


def test_novel_samples_flow(qapp, win):
    w = win
    w.new_page.doc_type.setCurrentIndex(w.new_page.doc_type.findData("novel"))
    assert not w.new_page.characters.isHidden()                       # 등장인물 입력칸
    run_samples(qapp, w, "novel")
    found = {(f["subject"], f["attribute"]) for f in w.output.report["findings"] if f["label"] == "contradiction"}
    assert {("이안", "eye_color"), ("이안", "location"), ("이안", "age"), ("해담", "status")} <= found
    # 탐지 유형 목록이 소설 팩으로 바뀌고, 고르면 그 유형만 보인다
    ids = [w.attr_filter.item(i).data(Qt.ItemDataRole.UserRole) for i in range(w.attr_filter.count())]
    assert "eye_color" in ids and "time_jump" not in ids
    w.attr_filter.item(ids.index("eye_color")).setCheckState(Qt.CheckState.Checked)
    assert w.report_page.cards and all(c.finding["attribute"] == "eye_color" for c in w.report_page.cards)


def test_sensitivity_filter_hides_low(qapp, win):
    w = win
    run_samples(qapp, w, "novel")
    n_all = len(w.report_page.cards)
    w.sensitivity.setCurrentText("낮음 — 확실한 것만")
    n_high = len(w.report_page.cards)
    assert 0 < n_high <= n_all
    assert all(c.finding["band"] == "high" for c in w.report_page.cards)


def test_reference_document_is_marked(qapp, win):
    setting = "인물: 이안\n- 나이: 스물한 살\n기준 시점: 1장\n".encode("utf-8")
    story = "1장\n이안은 스물다섯 살이었다. 이안이 웃었다.\n".encode("utf-8")
    out = analysis.run_analysis("novel", [("원고.txt", story), ("설정.txt", setting)])
    assert any(d["reference"] for d in out.report["documents"])
    wheres = {f["where"] for f in out.facts}
    assert any("설정 (설정)" in x for x in wheres)
    w = win
    w._done(out)
    caption = " ".join(l.text() for l in w.report_page.findChildren(qt_app.QLabel))
    assert "설정 (설정)" in caption
    w.show_facts("이안")
    cells = [w.facts_page.timeline.item(r, 1).text() for r in range(w.facts_page.timeline.rowCount())]
    assert cells and cells[0].startswith("설정 (설정)")                # 설정 문서가 먼저


def test_unready_doc_type_shows_notice(qapp, win):
    w = win
    w.new_page.doc_type.setCurrentIndex(w.new_page.doc_type.findData("report"))
    assert not w.new_page.unready.isHidden()
    assert not w.new_page.sample_btn.isEnabled() and not w.new_page.start_btn.isEnabled()


def test_reset(qapp, win):
    w = win
    run_samples(qapp, w)
    w.reset_btn.click()
    assert w.output is None and w.current_page() == "new" and len(w.feedback) == 0


# ---------------------------------------------------------------- 작업 스레드

def test_analysis_runs_in_worker_thread(qapp, win, monkeypatch, tmp_path):
    seen = {}
    real = qt_app.run_analysis

    def spy(*a, **k):
        seen["thread"] = threading.current_thread()
        time.sleep(0.3)                                  # 그동안 화면이 응답하는지 본다
        return real(*a, **k)

    monkeypatch.setattr(qt_app, "run_analysis", spy)
    w = win
    doc = tmp_path / "a.txt"
    doc.write_text("'Alpha' 프로젝트는 3개월 동안 진행했습니다. 'Alpha' 프로젝트는 4개월 동안 진행했습니다.", encoding="utf-8")
    assert w.new_page.files.add_paths([str(doc)]) == []
    w.new_page.start_btn.click()
    assert w.is_busy()
    assert not w.new_page.start_btn.isEnabled() and not w.new_page.sample_btn.isEnabled()
    ticks = 0
    t0 = time.monotonic()
    while w.is_busy():
        qapp.processEvents()                             # 주 스레드가 막히지 않는다
        ticks += 1
        time.sleep(0.01)
        assert time.monotonic() - t0 < 60
    qapp.processEvents()
    assert seen["thread"] is not threading.main_thread()
    assert ticks > 5
    assert w.output is not None and w.new_page.sample_btn.isEnabled()


def test_analysis_error_shows_kind_only(qapp, win, monkeypatch, no_modal_boxes):
    monkeypatch.setattr(qt_app, "run_analysis", lambda *a, **k: (_ for _ in ()).throw(ValueError("비밀본문")))
    w = win
    w.new_page.sample_btn.click()
    wait_done(qapp, w)
    kind, text = no_modal_boxes[-1]
    assert kind == "critical" and "ValueError" in text and "비밀본문" not in text
    assert w.output is None


# ---------------------------------------------------------------- 입력·표시 안전

def test_file_list_accepts_only_txt_docx_pdf(qapp, win, tmp_path):
    files = win.new_page.files
    ok = tmp_path / "a.docx"
    ok.write_bytes(b"PK\x03\x04")
    bad = tmp_path / "b.hwp"
    bad.write_bytes(b"x")
    rejected = files.add_paths([str(ok), str(bad), str(ok)])
    assert len(rejected) == 1 and "HWP" in rejected[0]
    assert files.paths == [ok] and files.count() == 1
    assert win.new_page.start_btn.isEnabled()


def test_document_html_is_not_interpreted():
    side = {"evidence": "<img src='http://192.0.2.1/x.png'><b>3개월</b>", "where": "<a href='x'>문서</a>",
            "location": {"start": 0, "value_start": 34, "value_end": 37}, "also_at": []}
    html = qt_app.evidence_html(side)
    assert "<img" not in html and "<b>" not in html and "<a " not in html
    assert "&lt;img" in html
    assert qt_app.label("<b>x</b>").textFormat() == Qt.TextFormat.PlainText


def _dialog_values() -> dict:
    s = QSettings(QSettings.Scope.UserScope, "QtProject")
    s.beginGroup("FileDialog")
    return {k: (s.contains(k), s.value(k)) for k in ("history", "lastVisited")}


def test_file_dialog_leaves_no_path_history(qapp, tmp_path):
    """Qt 파일 대화상자는 닫힐 때 최근 폴더를 QtProject 설정에 쓴다 → no_dialog_history 가 되돌린다."""
    import shiboken6
    from PySide6.QtWidgets import QFileDialog

    secret_dir = tmp_path / "SECRETDIR7"
    secret_dir.mkdir()
    doc = secret_dir / "a.txt"
    doc.write_text("x", encoding="utf-8")

    def use_dialog():
        dlg = QFileDialog(None, "t")
        dlg.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        dlg.setFileMode(QFileDialog.FileMode.ExistingFiles)
        dlg.setDirectory(str(secret_dir))
        dlg.selectFile(str(doc))
        dlg.accept()
        shiboken6.delete(dlg)

    before = _dialog_values()
    try:
        use_dialog()                                         # 되돌리지 않으면 기록이 남는다 (이 테스트가 의미 있는지 확인)
        assert "SECRETDIR7" in str(_dialog_values())
    finally:                                                  # 테스트가 남긴 기록을 원래대로
        s = QSettings(QSettings.Scope.UserScope, "QtProject")
        s.beginGroup("FileDialog")
        for k, (had, v) in before.items():
            if had:
                s.setValue(k, v)
            else:
                s.remove(k)
        s.endGroup()
        s.sync()
    assert _dialog_values() == before
    with qt_app.no_dialog_history():
        use_dialog()
    assert _dialog_values() == before and "SECRETDIR7" not in str(_dialog_values())
