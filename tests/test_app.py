"""4단계 완료 기준: 화면에서 전체 흐름 동작 (Streamlit AppTest, 브라우저 없이).

새 분석(샘플) → 모순 리포트 → [실제 모순]/[오탐] → 통계 파일 → 추출 정보.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from edit_document.feedback import FeedbackLog

APP = str(Path(__file__).parent.parent / "app" / "streamlit_app.py")


def test_stats_file_has_no_content():
    report = {"pack": {"id": "resume"}}
    finding = {"key": "k1", "attribute": "period", "label": "contradiction", "band": "high",
               "cross_document": True, "subject": "비밀 프로젝트", "reason": "3개월 ↔ 4개월",
               "a": {"evidence": "비밀 문장"}, "b": {"evidence": "비밀 문장2"}}
    fb = FeedbackLog()
    fb.record(report, finding, "real")
    fb.record(report, {**finding, "key": "k2", "attribute": "metric"}, "false_positive")
    fb.record(report, finding, "false_positive")            # 같은 항목 다시 누르면 덮어씀
    text = fb.export_stats_json(date(2026, 12, 4))
    data = json.loads(text)
    assert data["total"] == 2 and data["false_positive_rate"] == 1.0
    assert set(data["rows"][0]) == {"pack", "attribute", "engine_label", "band", "cross_document",
                                    "user_verdict", "count"}
    for secret in ("비밀", "3개월", "문장"):
        assert secret not in text
    with pytest.raises(ValueError):
        fb.record(report, finding, "maybe")


@pytest.fixture
def app():
    st_testing = pytest.importorskip("streamlit.testing.v1")
    at = st_testing.AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    return at


def _button(at, label):
    return next(b for b in at.button if b.label == label)


def test_full_flow_with_samples(app):
    at = app
    assert "문서는 이 PC에서 처리됩니다" in " ".join(m.value for m in at.markdown)

    _button(at, "샘플 문서로 체험하기").click().run()
    assert not at.exception
    assert at.session_state.page == "report"
    report = at.session_state.report
    assert report["summary"]["contradictions"] >= 5
    assert any(m.label == "모순 · 신뢰도 높음" for m in at.metric)

    # 피드백 버튼
    first = report["findings"][0]
    next(b for b in at.button if b.key == f"real_{first['key']}").click().run()
    second = report["findings"][1]
    next(b for b in at.button if b.key == f"fp_{second['key']}").click().run()
    assert not at.exception
    fb = at.session_state.feedback
    assert fb.verdict_of(first["key"]) == "real" and fb.verdict_of(second["key"]) == "false_positive"
    stats = json.loads(fb.export_stats_json())
    assert stats["total"] == 2

    # 리포트 → 추출 정보 이동
    next(b for b in at.button if b.key == f"go_{first['key']}").click().run()
    assert not at.exception
    assert at.session_state.page == "facts"
    assert at.session_state.subject == first["subject"]
    assert len(at.dataframe) == 2


def test_sensitivity_filter_hides_low(app):
    at = app
    _button(at, "샘플 문서로 체험하기").click().run()
    n_all = sum(1 for b in at.button if b.key and b.key.startswith("real_"))
    at.sidebar.selectbox(key="sensitivity").select("낮음 — 확실한 것만").run()
    n_high = sum(1 for b in at.button if b.key and b.key.startswith("real_"))
    assert 0 < n_high <= n_all


def test_unready_doc_type_shows_notice(app):
    at = app
    at.selectbox(key="doc_type").select("report").run()
    assert not at.exception
    assert any("다음 단계" in i.value for i in at.info)


def test_novel_samples_flow(app):
    at = app
    at.selectbox(key="doc_type").select("novel").run()
    assert not at.exception
    assert any(t.key == "characters" for t in at.text_area)          # 등장인물 입력칸
    _button(at, "샘플 문서로 체험하기").click().run()
    assert not at.exception
    report = at.session_state.report
    found = {(f["subject"], f["attribute"]) for f in report["findings"] if f["label"] == "contradiction"}
    assert {("이안", "eye_color"), ("이안", "location"), ("이안", "age"), ("해담", "status")} <= found

