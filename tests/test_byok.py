"""8단계 BYOK — Claude 고급 분석 (가짜 클라이언트로, 실제 네트워크·실제 키 없이).

- 확인(approve)하지 않은 요청은 보내지 않는다 / 확인한 요청만 보낸다.
- 보내는 동안에만 netguard 허용 범위가 열린다. 파일 이름·경로는 보내지 않는다.
- 모델 응답을 믿지 않는다: 형식이 틀리거나 실패하면 규칙 결과로 대체한다.
- 키는 keyring 에만 (테스트는 메모리 keyring). 오류 메시지에 키가 없다.
- 화면: 분석 방식 선택 → 키 입력 → 전송 확인 → 결과 (취소하면 아무것도 보내지 않음).
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from edit_document import netguard
from edit_document.claude import (JUDGE_NOTICE, MODEL, ClaudeExtractor, ClaudeJudge, SendNotApproved,
                                  estimate_tokens, format_cost)
from edit_document.keystore import (KeyStoreError, delete_api_key, has_api_key, load_api_key,
                                    looks_like_api_key, save_api_key)
from edit_document.packs import builtin_pack
from edit_document.pipeline import AnalysisSession
from edit_document.rules import RuleExtractor, RuleJudge
from helpers import FakeClaude

ROOT = Path(__file__).parent.parent
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import analysis  # noqa: E402

TEXT = "'Alpha' 프로젝트는 3개월 동안 진행했습니다. 'Alpha' 프로젝트는 4개월 동안 진행했습니다."
SECRET_NAME = "비밀_파일이름_XYZ.txt"
FAKE_KEY = "sk-ant-test-" + "a" * 40


def _session(judge=None, extractor=None) -> AnalysisSession:
    s = AnalysisSession(builtin_pack("resume"), extractor or RuleExtractor(), judge, local_only=False)
    s.add_bytes(TEXT.encode("utf-8"), SECRET_NAME)
    return s


# ---------------------------------------------------------------- 판정 (BYOK-판정만)

def test_judge_sends_nothing_without_approval():
    fake = FakeClaude()
    judge = ClaudeJudge(fake)
    with _session(judge) as s:
        pairs = s.candidates()
        assert pairs
        with pytest.raises(SendNotApproved):
            judge.judge(pairs, s.pack)
    assert fake.calls == []


def test_judge_sends_only_approved_plan_and_uses_claude_verdicts():
    seen_scope = []

    def responder(kind, user):
        seen_scope.append(netguard._scope())           # 보내는 동안에만 허용 범위가 열려 있다
        return None

    fake = FakeClaude(responder)
    judge = ClaudeJudge(fake)
    with _session(judge) as s:
        pairs = s.candidates()
        plan = judge.plan(pairs, s.pack)
        assert plan.kind == "judge" and plan.pairs == len(pairs) and plan.sentences >= 1
        assert plan.notice() == JUDGE_NOTICE
        judge.approve(plan)
        result = s.analyze()
    assert len(fake.calls) == len(plan.requests)
    call = fake.calls[0]
    assert call["model"] == MODEL
    assert call["thinking"] == {"type": "adaptive"}
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["fallbacks"] == "default"
    user = call["messages"][0]["content"]
    assert "3개월" in user and SECRET_NAME not in user and "비밀_파일이름" not in user
    assert seen_scope and all(sc is not None and "api.anthropic.com" in sc["hosts"] for sc in seen_scope)
    assert netguard._scope() is None
    rep = result.report
    assert rep["mode"] == "byok" and rep["notice"]
    assert rep["findings"] and all(f["judge"] == "claude" for f in rep["findings"])
    assert judge.stats.claude_items == len(pairs) and judge.stats.fallback_items == 0


def test_changed_request_is_not_covered_by_old_approval():
    fake = FakeClaude()
    judge = ClaudeJudge(fake)
    with _session(judge) as s:
        pairs = s.candidates()
        judge.approve(judge.plan(pairs, s.pack))
        s.add_bytes("'Alpha' 프로젝트는 5개월 동안 진행했습니다.".encode("utf-8"), "c.txt")
        with pytest.raises(SendNotApproved):
            judge.judge(s.candidates(), s.pack)
    assert fake.calls == []


@pytest.mark.parametrize("response", [
    "이건 JSON 이 아님",
    {"verdicts": [{"id": "P99", "label": "contradiction", "confidence": "high", "reason": "없는 쌍"}]},
    {"verdicts": [{"id": "P1", "label": "모순", "confidence": "high", "reason": "틀린 label"}]},
    RuntimeError("연결 실패"),
])
def test_bad_or_failed_response_falls_back_to_rules(response):
    fake = FakeClaude(lambda kind, user: response)
    judge = ClaudeJudge(fake)
    with _session(judge) as s:
        pairs = s.candidates()
        judge.approve(judge.plan(pairs, s.pack))
        got = judge.judge(pairs, s.pack)
        expected = RuleJudge().judge(pairs, s.pack)
    assert [v.label for v in got] == [v.label for v in expected]
    assert all(v.judge != "claude" for v in got)
    assert judge.stats.fallback_items == len(pairs) and judge.stats.claude_items == 0


def test_refusal_falls_back_and_is_counted():
    fake = FakeClaude(stop_reason="refusal")
    judge = ClaudeJudge(fake)
    with _session(judge) as s:
        pairs = s.candidates()
        judge.approve(judge.plan(pairs, s.pack))
        judge.judge(pairs, s.pack)
    assert judge.stats.errors == {"refusal": 1}


# ---------------------------------------------------------------- 추출 (BYOK-추출까지)

def test_extractor_collects_without_sending_then_sends_after_approval():
    fake = FakeClaude()
    ex = ClaudeExtractor(fake)
    ex.collecting = True
    with AnalysisSession(builtin_pack("resume"), ex, ClaudeJudge(FakeClaude()), local_only=False) as s:
        s.add_bytes(TEXT.encode("utf-8"), SECRET_NAME)
        ex.collecting = False
        plan = ex.pending_plan()
        assert plan.kind == "extract" and plan.paragraphs >= 1 and plan.chars == len(TEXT)
        assert "외부 API로 전송됩니다" in plan.notice() and "예상 비용" in plan.notice()
        assert fake.calls == []
        ex.approve(plan)
        s.reextract()
        facts = s.store.facts()
    assert len(fake.calls) == len(plan.requests)
    assert SECRET_NAME not in fake.calls[0]["messages"][0]["content"]
    claude_facts = [f for f in facts if f.extractor == "claude"]
    assert {f.value for f in claude_facts} == {"3개월", "4개월"}


def test_extractor_drops_values_not_in_sentence():
    def responder(kind, user):
        return {"facts": [
            {"s": "s1", "subject": "Alpha", "attribute": "period", "value": "99개월", "qualifier": "", "confidence": "high"},
            {"s": "s9", "subject": "Alpha", "attribute": "period", "value": "3개월", "qualifier": "", "confidence": "high"},
            {"s": "s1", "subject": "Alpha", "attribute": "없는항목", "value": "3개월", "qualifier": "", "confidence": "high"},
        ]}

    ex = ClaudeExtractor(FakeClaude(responder))
    with AnalysisSession(builtin_pack("resume"), RuleExtractor(), local_only=False) as s:
        s.add_bytes(TEXT.encode("utf-8"), "a.txt")
        doc = s._splits[0]
        ex.approve(ex.plan(doc, s.pack))
        facts = ex.extract(doc, s.pack)
    assert not [f for f in facts if f.extractor == "claude"]


# ---------------------------------------------------------------- 화면용 단계 실행 (app/analysis.ByokRun)

@pytest.mark.parametrize("mode", ["judge", "extract"])
def test_byok_run_steps(mode):
    fake = FakeClaude()
    run = analysis.ByokRun("resume", [(SECRET_NAME, TEXT.encode("utf-8"))], "", mode, lambda: fake)
    try:
        plan = run.prepare()
        assert fake.calls == []                               # 확인 전에는 아무것도 보내지 않는다
        if mode == "extract":
            assert plan.kind == "extract"
            plan = run.send_extraction(plan)
            assert fake.calls
        assert plan.kind == "judge"
        before = len(fake.calls)
        out = run.finish(plan)
        assert len(fake.calls) == before + len(plan.requests)
    finally:
        run.close()
    assert fake.closed
    b = out.byok
    assert b["mode"] == mode and b["requests"] == len(fake.calls) and b["failed_requests"] == 0
    assert b["judged_by_claude"] >= 1 and b["cost"] is not None and b["errors"] == {}
    assert out.report["mode"] == "byok" and out.report["summary"]["contradictions"] >= 1


def test_byok_run_without_candidates_sends_nothing():
    fake = FakeClaude()
    run = analysis.ByokRun("resume", [("a.txt", "평범한 문장입니다.".encode("utf-8"))], "", "judge", lambda: fake)
    try:
        assert run.prepare() is None
        out = run.finish(None)
    finally:
        run.close()
    assert fake.calls == [] and out.byok["requests"] == 0


def test_cost_estimate_and_tokens():
    assert estimate_tokens("가나다") == 3
    assert estimate_tokens("abcdefg") == 2
    assert format_cost(None) == "?" and format_cost(0.0001) == "0.01" and format_cost(1.234) == "1.23"


# ---------------------------------------------------------------- 키 보관

def test_keystore_roundtrip(memory_keyring):
    assert not has_api_key()
    save_api_key("  " + FAKE_KEY + "\n")
    assert load_api_key() == FAKE_KEY and has_api_key()
    assert memory_keyring.store == {("EditDocument", "anthropic_api_key"): FAKE_KEY}
    assert delete_api_key() is True and not has_api_key()
    assert delete_api_key() is False


def test_keystore_rejects_bad_shape_without_echoing_it():
    bad = "not-a-key-secret123"
    with pytest.raises(KeyStoreError) as e:
        save_api_key(bad)
    assert bad not in str(e.value)
    assert not looks_like_api_key("sk-ant-") and looks_like_api_key(FAKE_KEY)


def test_client_factory_needs_saved_key():
    with pytest.raises(KeyStoreError):
        analysis.keyring_client_factory()


def test_make_client_builds_without_network(memory_keyring):
    save_api_key(FAKE_KEY)
    client = analysis.keyring_client_factory()               # 만들기만 하고 부르지 않는다
    try:
        assert str(client.base_url).startswith("https://api.anthropic.com")
    finally:
        client.close()


# ---------------------------------------------------------------- 네트워크 허용 범위 (새 프로세스)

_NET = r'''
import json, socket, threading
from edit_document import netguard
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(5)     # 시험용 서버는 차단 장치 설치 전에
netguard.install_network_guard()
port = srv.getsockname()[1]
out = {}

def try_connect(host, p):
    c = socket.socket()
    try:
        c.connect((host, p)); return "ok"
    except netguard.NetworkBlocked:
        return "blocked"
    except OSError:
        return "oserror"
    finally:
        c.close()

out["outside"] = try_connect("127.0.0.1", port)
with netguard.allow_hosts(["localhost"], [port]):
    out["inside"] = try_connect("localhost", port)
    out["other_port"] = try_connect("127.0.0.1", port + 1 if port < 65535 else port - 1)
    res = {}
    t = threading.Thread(target=lambda: res.setdefault("v", try_connect("localhost", port)))
    t.start(); t.join()
    out["other_thread"] = res["v"]
out["after"] = try_connect("127.0.0.1", port)
print(json.dumps(out))
'''

_STRICT = r'''
from edit_document import netguard
netguard.install_network_guard(strict=True)
try:
    with netguard.allow_hosts(["api.anthropic.com"]):
        pass
    print("opened")
except netguard.NetworkBlocked:
    print("refused")
'''


def _py(code: str) -> str:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), os.environ.get("PYTHONPATH", "")])}
    done = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], capture_output=True, env=env, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-2000:]
    return done.stdout.decode("utf-8").strip().splitlines()[-1]


def test_allow_hosts_opens_only_named_host_port_and_thread():
    import json

    out = json.loads(_py(_NET))
    assert out == {"outside": "blocked", "inside": "ok", "other_port": "blocked",
                   "other_thread": "blocked", "after": "blocked"}


def test_strict_guard_never_opens():
    assert _py(_STRICT) == "refused"


# ---------------------------------------------------------------- 화면 (offscreen)

@pytest.fixture
def gui(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    import qt_app

    app = qt_app.make_app([])
    shown: list[tuple[str, str]] = []
    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(qt_app.QMessageBox, kind,
                            lambda parent, title, text, *a, _k=kind, **kw: shown.append((_k, text)))
    w = qt_app.MainWindow()
    w.show()
    yield app, w, shown, qt_app
    w.close()
    w.deleteLater()
    app.processEvents()


def _wait(app, w, timeout=120):
    t0 = time.monotonic()
    while w.is_busy():
        app.processEvents()
        time.sleep(0.01)
        assert time.monotonic() - t0 < timeout
    app.processEvents()


def test_gui_offers_claude_modes_and_hides_key_box_in_local(gui):
    app, w, shown, qt_app = gui
    p = w.new_page
    assert set(p.engine_buttons) == {"local", "judge", "extract"}
    assert p.mode() == "local" and p.key_box.isHidden()
    assert "준비 중" not in p.engine_buttons["judge"].text()
    p.engine_buttons["judge"].setChecked(True)
    assert p.mode() == "judge" and not p.key_box.isHidden()
    assert "없음" in p.key_status.text() and "Anthropic" in p.mode_notice.text()
    p.engine_buttons["local"].setChecked(True)
    assert p.key_box.isHidden() and "이 PC" in p.mode_notice.text()


@pytest.mark.parametrize("mode", ["judge", "extract"])
def test_gui_byok_flow_asks_key_confirms_and_shows_summary(gui, memory_keyring, mode):
    app, w, shown, qt_app = gui
    fake = FakeClaude()
    plans = []
    asked = []
    w.ask_api_key = lambda parent: asked.append(1) or FAKE_KEY
    w.confirm_send = lambda parent, plan: plans.append(plan) or True
    w.byok_client_factory = lambda: fake
    p = w.new_page
    p.engine_buttons[mode].setChecked(True)
    p.sample_btn.click()
    _wait(app, w)
    assert asked == [1] and load_api_key() == FAKE_KEY            # 키가 없어 먼저 입력받아 keyring 에 저장
    assert [pl.kind for pl in plans] == (["extract", "judge"] if mode == "extract" else ["judge"])
    assert len(fake.calls) == sum(len(pl.requests) for pl in plans)
    assert w.output is not None and w.output.byok["mode"] == mode
    assert w.byok_run is None and fake.closed
    texts = [lbl.text() for lbl in w.report_page.findChildren(qt_app.QLabel)]
    assert any("Claude 고급 분석" in t for t in texts)
    assert any(t == "Claude 판정" for t in texts)
    summary = qt_app.send_summary(plans[-1])
    assert JUDGE_NOTICE in summary and "예상 비용" in summary and "api.anthropic.com" in summary


def test_gui_cancel_sends_nothing(gui, memory_keyring):
    app, w, shown, qt_app = gui
    save_api_key(FAKE_KEY)
    fake = FakeClaude()
    w.ask_api_key = lambda parent: pytest.fail("키가 있으면 묻지 않는다")
    w.confirm_send = lambda parent, plan: False
    w.byok_client_factory = lambda: fake
    w.new_page.engine_buttons["judge"].setChecked(True)
    w.new_page.sample_btn.click()
    _wait(app, w)
    assert fake.calls == [] and w.output is None and w.byok_run is None
    assert "아무것도 보내지 않았습니다" in w.new_page.status.text()
    assert w.new_page.sample_btn.isEnabled()


def test_gui_no_key_entered_does_not_start(gui, memory_keyring):
    app, w, shown, qt_app = gui
    w.ask_api_key = lambda parent: None
    w.confirm_send = lambda parent, plan: pytest.fail("시작하지 않아야 한다")
    w.new_page.engine_buttons["extract"].setChecked(True)
    w.new_page.sample_btn.click()
    _wait(app, w)
    assert w.output is None and not w.is_busy()


def test_gui_failed_requests_warn_with_kind_only(gui, memory_keyring):
    app, w, shown, qt_app = gui
    save_api_key(FAKE_KEY)

    class AuthenticationError(Exception):
        pass

    fake = FakeClaude(lambda kind, user: AuthenticationError("비밀 응답 내용"))
    w.confirm_send = lambda parent, plan: True
    w.byok_client_factory = lambda: fake
    w.new_page.engine_buttons["judge"].setChecked(True)
    w.new_page.sample_btn.click()
    _wait(app, w)
    assert w.output is not None and w.output.byok["judged_by_claude"] == 0       # 규칙 결과로 채움
    kind, text = shown[-1]
    assert kind == "warning" and "API 키가 올바르지 않거나" in text and "비밀 응답 내용" not in text


def test_gui_key_buttons(gui, memory_keyring):
    app, w, shown, qt_app = gui
    p = w.new_page
    w.ask_api_key = lambda parent: FAKE_KEY
    p.engine_buttons["judge"].setChecked(True)
    assert not p.key_del_btn.isEnabled()
    p.key_btn.click()
    assert load_api_key() == FAKE_KEY and "저장됨" in p.key_status.text() and p.key_del_btn.isEnabled()
    p.key_del_btn.click()
    assert load_api_key() is None and "없음" in p.key_status.text()
    w.ask_api_key = lambda parent: "잘못된 키"
    p.key_btn.click()
    assert load_api_key() is None and shown and shown[-1][0] == "warning" and "잘못된 키" not in shown[-1][1]


def test_confirm_dialog_shows_what_will_be_sent(gui):
    app, w, shown, qt_app = gui
    judge = ClaudeJudge(FakeClaude())
    with _session(judge) as s:
        plan = judge.plan(s.candidates(), s.pack)
    d = qt_app.ConfirmSendDialog(w, plan)
    assert d.detail.isHidden() and d.cancel_btn.isDefault()          # 기본은 '보내지 않기', 보낼 글은 접혀 있다
    assert d.detail.toPlainText().count("── 요청") == len(plan.requests)
    assert "3개월" in d.detail.toPlainText() and SECRET_NAME not in d.detail.toPlainText()
    d.detail_btn.click()
    assert not d.detail.isHidden()
    d.reject()


def test_real_sdk_request_shape_with_mock_transport():
    """실제 anthropic SDK 로 요청을 만들어 보낸다 (전송 계층만 가짜 — 소켓을 열지 않음)."""
    import json

    import anthropic
    import httpx2

    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append((str(req.url), req.headers.get("anthropic-beta"), body))
        ids = [i["id"] for i in json.loads(body["messages"][0]["content"].split("<pairs>\n", 1)[1].rsplit("\n</pairs>", 1)[0])]
        text = json.dumps({"verdicts": [{"id": i, "label": "contradiction", "confidence": "medium", "reason": "근거가 다름"}
                                        for i in ids]}, ensure_ascii=False)
        return httpx2.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": MODEL,
            "content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": text}],
            "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 1234, "output_tokens": 56}})

    client = anthropic.Anthropic(api_key=FAKE_KEY, max_retries=0, http_client=anthropic.DefaultHttpxClient(
        transport=httpx2.MockTransport(handler), trust_env=False, follow_redirects=False))
    judge = ClaudeJudge(client)
    with _session(judge) as s:
        pairs = s.candidates()
        judge.approve(judge.plan(pairs, s.pack))
        got = judge.judge(pairs, s.pack)
    url, beta, body = seen[0]
    assert url.startswith("https://api.anthropic.com/v1/messages") and beta == "server-side-fallback-2026-07-01"
    assert body["model"] == MODEL and body["fallbacks"] == "default" and body["thinking"] == {"type": "adaptive"}
    assert body["output_config"]["effort"] == "medium" and body["output_config"]["format"]["type"] == "json_schema"
    assert all(v.judge == "claude" and v.confidence == 0.65 for v in got)
    assert judge.stats.input_tokens == 1234 and judge.stats.output_tokens == 56
