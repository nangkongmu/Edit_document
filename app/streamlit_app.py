r"""문서 일관성 검사기 — Streamlit 시험판 (4단계 최소 GUI).

    .venv\Scripts\streamlit run app\streamlit_app.py

화면: ① 새 분석 → ② 모순 리포트 → ③ 추출 정보.  127.0.0.1 에서만 열린다 (.streamlit/config.toml).
최종 화면은 7단계에서 PySide6 로 다시 만든다. 이 파일은 엔진 API(AnalysisSession·report·feedback)만 쓴다.
"""

from __future__ import annotations

import sys
from datetime import date
from html import escape
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from edit_document import LOCAL_MODE_NOTICE, __version__  # noqa: E402
from edit_document.feedback import FeedbackLog  # noqa: E402
from edit_document.models import confidence_band  # noqa: E402
from edit_document.packs import builtin_pack  # noqa: E402
from edit_document.pipeline import AnalysisSession  # noqa: E402
from edit_document.reader import DocumentError  # noqa: E402
from edit_document.report import to_json  # noqa: E402
from edit_document.rules import RuleExtractor  # noqa: E402
from edit_document.samples import sample_characters, sample_files  # noqa: E402
from edit_document.characters import parse_character_lines  # noqa: E402

# ---------------------------------------------------------------- 디자인 (우드 톤)

C = {
    "bg": "#FAF6EF", "accent": "#6B4A35", "text": "#3D2F25",
    "high": "#B5473A", "medium": "#C98A2B", "low": "#8C7B6B", "ok": "#5F7F4E",
}
BAND_TEXT = {"high": "높음", "medium": "중간", "low": "낮음(확인 필요)"}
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

CSS = f"""
<style>
.block-container {{ padding-top: 2rem; max-width: 1200px; }}
.ed-badge {{ display:inline-block; padding:2px 10px; border-radius:999px; color:#fff;
            font-size:0.85rem; font-weight:600; margin-right:6px; }}
.ed-tag {{ display:inline-block; padding:1px 8px; border-radius:6px; border:1px solid {C['low']};
          color:{C['text']}; font-size:0.8rem; margin-right:6px; }}
.ed-title {{ font-size:1.1rem; font-weight:700; color:{C['text']}; margin:4px 0; }}
.ed-reason {{ color:{C['text']}; margin:2px 0 8px 0; }}
.ed-ev {{ background:#fff; border:1px solid #E6DCCB; border-radius:8px; padding:10px 12px; min-height:84px; }}
.ed-where {{ color:{C['low']}; font-size:0.82rem; margin-bottom:4px; }}
.ed-ev mark {{ background:#F3D9A4; color:{C['text']}; padding:0 2px; border-radius:3px; font-weight:700; }}
.ed-also {{ color:{C['low']}; font-size:0.78rem; margin-top:4px; }}
.ed-notice {{ background:#EFE6D6; border-left:4px solid {C['accent']}; padding:8px 12px; border-radius:4px; }}
.ed-legal {{ background:#F6E7E4; border-left:4px solid {C['high']}; padding:8px 12px; border-radius:4px; }}
</style>
"""


# ---------------------------------------------------------------- 상태

def init_state() -> None:
    ss = st.session_state
    ss.setdefault("page", "new")
    ss.setdefault("report", None)
    ss.setdefault("facts", [])
    ss.setdefault("errors", [])
    ss.setdefault("feedback", FeedbackLog())
    ss.setdefault("subject", None)


def go(page: str, subject: str | None = None) -> None:
    st.session_state.page = page
    if subject is not None:
        st.session_state.subject = subject


def reset() -> None:
    for k in ("report", "facts", "errors", "subject", "characters"):
        st.session_state.pop(k, None)
    st.session_state.feedback = FeedbackLog()
    st.session_state.page = "new"


# ---------------------------------------------------------------- 분석 실행

def run_analysis(pack_id: str, files: list[tuple[str, bytes]], characters: str = "") -> None:
    pack = builtin_pack(pack_id)
    errors: list[str] = []
    with AnalysisSession(pack, RuleExtractor(), characters=parse_character_lines(characters)) as s:
        for name, data in files:
            try:
                s.add_bytes(data, name)
            except DocumentError as e:
                errors.append(f"{name}: {e}")
        result = s.analyze()
        labels = {d: l for d, l, _ in s.store.documents()}
        seq = s.store.reading_order()          # 설정 문서가 먼저 (소설 v4)
        facts = [{
            "subject": f.subject,
            "attribute": f.attribute,
            "항목": pack.attribute(f.attribute).label,
            "측정 대상": f.qualifier or "",
            "값": f.value,
            "비교값": f.compare_value,
            "위치": f.location.describe(labels.get(f.location.doc_id)),
            "문서": labels.get(f.location.doc_id, ""),
            "줄": f.location.line,
            "_seq": seq.get(f.location.doc_id, 0),
            "추출 신뢰도": BAND_TEXT[confidence_band(f.confidence).value],
            "근거 문장": f.evidence,
        } for f in s.store.facts()]
    # 세션 DB(메모리)는 여기서 닫힌다. 화면에 필요한 결과만 남긴다.
    st.session_state.report = result.report
    st.session_state.facts = facts
    st.session_state.errors = errors
    st.session_state.feedback = FeedbackLog()
    st.session_state.subject = None
    st.session_state.page = "report"


# ---------------------------------------------------------------- 화면 1: 새 분석

def page_new() -> None:
    st.header("새 분석")
    st.markdown(f'<div class="ed-notice">🔒 {escape(LOCAL_MODE_NOTICE)}</div>', unsafe_allow_html=True)
    st.write("")

    doc_type = st.selectbox("문서 유형", list(DOC_TYPES), format_func=DOC_TYPES.get, key="doc_type")
    if doc_type not in READY:
        st.info("이 문서 유형은 다음 단계에서 지원할 예정입니다. 지금은 자소서·이력서와 소설만 분석할 수 있습니다.")
        return
    for notice in builtin_pack(doc_type).notices:
        st.caption(f"ℹ️ {notice}")

    st.radio("분석 방식", ["무료 로컬 모드 (규칙 기반)"], key="engine",
             help="Claude 고급 분석(BYOK)은 이후 단계에서 추가됩니다.")
    st.caption("Claude 고급 분석(BYOK)은 준비 중입니다.")

    uploads = st.file_uploader(
        "문서 불러오기 (TXT · DOCX · PDF, 여러 개 가능 — 문서 사이의 불일치도 찾습니다)",
        type=["txt", "docx", "pdf"], accept_multiple_files=True, key="uploads",
    )
    st.caption("HWP는 PDF나 DOCX로 변환해서 올려 주세요. 파일 하나당 최대 20MB.")
    if doc_type == "novel":
        st.text_area("등장인물 (선택) — 한 줄에 한 명, 별칭은 쉼표로", key="characters", height=100,
                     placeholder="김민수, 민수, 민수 씨\n지은",
                     help="입력하지 않아도 이름을 자동으로 찾지만, 흔한 낱말과 같은 이름(예: 노을)은 놓칠 수 있습니다. "
                          "입력한 내용은 이 화면에서만 쓰고 저장하지 않습니다.")

    c1, c2 = st.columns([1, 1])
    # 화면 이동(page)은 사이드바 위젯 상태라서, 버튼 콜백(다음 실행 전)에서만 바꿀 수 있다.
    c1.button("분석 시작", type="primary", disabled=not uploads, width="stretch",
              on_click=_analyze_uploads)
    c2.button("샘플 문서로 체험하기", width="stretch", on_click=_analyze_samples,
              help=SAMPLE_HELP.get(doc_type, ""))


def _analyze_uploads() -> None:
    ss = st.session_state
    chars = ss.get("characters", "") if ss.doc_type == "novel" else ""
    run_analysis(ss.doc_type, [(u.name, u.getvalue()) for u in (ss.get("uploads") or [])], chars)


def _analyze_samples() -> None:
    doc_type = st.session_state.doc_type
    run_analysis(doc_type, [(p.name, p.read_bytes()) for p in sample_files(doc_type)],
                 sample_characters(doc_type))


# ---------------------------------------------------------------- 화면 2: 모순 리포트

def _evidence_html(side: dict) -> str:
    ev = side["evidence"]
    loc = side["location"]
    vs, ve = loc.get("value_start"), loc.get("value_end")
    if vs is not None and ve is not None:
        a, b = vs - loc["start"], ve - loc["start"]
        body = escape(ev[:a]) + "<mark>" + escape(ev[a:b]) + "</mark>" + escape(ev[b:])
    else:
        body = escape(ev)
    also = ""
    if side["also_at"]:
        also = f'<div class="ed-also">같은 값이 {len(side["also_at"])}곳 더: ' + escape(" / ".join(side["also_at"])) + "</div>"
    return f'<div class="ed-ev"><div class="ed-where">{escape(side["where"])}</div>{body}{also}</div>'


def _finding_card(report: dict, f: dict) -> None:
    fb: FeedbackLog = st.session_state.feedback
    color = C[f["band"]] if f["label"] == "contradiction" else C["low"]
    head = (f'<span class="ed-badge" style="background:{color}">'
            f'{LABEL_TEXT[f["label"]]} · 신뢰도 {BAND_TEXT[f["band"]]}</span>')
    if f["cross_document"]:
        head += '<span class="ed-tag">문서 간</span>'
    title = f'{escape(f["subject"])} · {escape(f["attribute_label"])}'
    if f["qualifier"]:
        title += f' · {escape(f["qualifier"])}'
    with st.container(border=True):
        st.markdown(f'{head}<div class="ed-title">{f["id"]}. {title}</div>'
                    f'<div class="ed-reason">{escape(f["reason"])}</div>', unsafe_allow_html=True)
        c1, c2 = st.columns(2)
        c1.markdown(_evidence_html(f["a"]), unsafe_allow_html=True)
        c2.markdown(_evidence_html(f["b"]), unsafe_allow_html=True)
        verdict = fb.verdict_of(f["key"])
        b1, b2, b3, b4 = st.columns([1, 1, 1.2, 2.2])
        b1.button("실제 모순", key=f"real_{f['key']}", width="stretch",
                  type="primary" if verdict == "real" else "secondary",
                  on_click=fb.record, args=(report, f, "real"))
        b2.button("오탐", key=f"fp_{f['key']}", width="stretch",
                  type="primary" if verdict == "false_positive" else "secondary",
                  on_click=fb.record, args=(report, f, "false_positive"))
        b3.button("추출 정보 보기", key=f"go_{f['key']}", width="stretch",
                  on_click=go, args=("facts", f["subject"]))
        if verdict:
            b4.markdown(f"판정 저장됨: **{'실제 모순' if verdict == 'real' else '오탐'}**")


def page_report() -> None:
    report = st.session_state.report
    st.header("모순 리포트")
    if report is None:
        st.info("아직 분석한 문서가 없습니다.")
        st.button("새 분석으로", on_click=go, args=("new",))
        return
    for e in st.session_state.errors:
        st.error(e)
    for n in report["pack"]["notices"]:
        st.markdown(f'<div class="ed-legal">{escape(n)}</div>', unsafe_allow_html=True)

    s = report["summary"]
    b = s["contradictions_by_band"]
    docs = ", ".join(d["label"] + (" (설정)" if d.get("reference") else "") for d in report["documents"])
    st.caption(f"{report['pack']['name']} · 문서 {s['documents']}개 ({docs}) · 추출한 사실 {s['facts']}개 · 비교한 후보 {s['candidates']}쌍")
    if any(d.get("reference") for d in report["documents"]):
        st.caption("(설정) 표시 문서는 설정·세계관 문서로 보고, 올린 순서와 상관없이 원고보다 먼저 읽었습니다 "
                   "(나이·시간 흐름 비교의 기준).")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("모순 · 신뢰도 높음", b["high"])
    m2.metric("모순 · 신뢰도 중간", b["medium"])
    m3.metric("확인 필요 (낮음)", b["low"])
    m4.metric("변화로 판단 · 보류", s["changes"] + s["unknown"])

    bands = SENSITIVITY[st.session_state.get("sensitivity", next(iter(SENSITIVITY)))]
    attrs = set(st.session_state.get("attr_filter") or [])
    shown = [f for f in report["findings"]
             if (f["label"] != "contradiction" or f["band"] in bands)
             and (not attrs or f["attribute"] in attrs)]
    show_changes = st.toggle("변화로 판단·보류 항목도 보기", value=False, key="show_changes")
    if not show_changes:
        shown = [f for f in shown if f["label"] == "contradiction"]

    if not report["findings"]:
        st.markdown(f'<div class="ed-notice" style="border-color:{C["ok"]}">✔ 일치 — 서로 다르게 적힌 내용을 찾지 못했습니다.</div>',
                    unsafe_allow_html=True)
    elif not shown:
        st.info("현재 민감도·탐지 유형 설정으로 보이는 항목이 없습니다. 왼쪽 설정을 바꿔 보세요.")
    for f in shown:
        _finding_card(report, f)

    st.divider()
    st.subheader("내보내기")
    fb: FeedbackLog = st.session_state.feedback
    e1, e2 = st.columns(2)
    with e1:
        st.markdown("**통계 파일** — 문서 내용 없이 문서 유형·모순 유형·판정·앱 버전만 담깁니다.")
        st.download_button(f"통계 파일 내보내기 (판정 {len(fb)}건)", data=fb.export_stats_json(),
                           file_name=f"edit_document_stats_{date.today():%Y%m%d}.json",
                           mime="application/json", disabled=len(fb) == 0, key="dl_stats")
    with e2:
        st.markdown("**리포트(JSON)**")
        ok = st.checkbox("원문 근거 문장이 포함됩니다. 확인했습니다.", key="confirm_export")
        st.download_button("리포트 내보내기", data=to_json(report), file_name="edit_document_report.json",
                           mime="application/json", disabled=not ok, key="dl_report")


# ---------------------------------------------------------------- 화면 3: 추출 정보

def page_facts() -> None:
    st.header("추출 정보")
    facts = st.session_state.facts
    report = st.session_state.report
    if not facts:
        st.info("추출한 정보가 없습니다. 먼저 문서를 분석해 주세요.")
        st.button("새 분석으로", on_click=go, args=("new",))
        return
    subjects = sorted({f["subject"] for f in facts})
    current = st.session_state.subject if st.session_state.subject in subjects else subjects[0]
    subject = st.selectbox("대상", subjects, index=subjects.index(current))
    st.session_state.subject = subject

    rows = [f for f in facts if f["subject"] == subject]
    # 같은 (항목, 측정 대상)에 값이 둘 이상이면 충돌
    groups: dict[tuple, set] = {}
    for r in rows:
        groups.setdefault((r["attribute"], r["측정 대상"]), set()).add(r["비교값"])
    conflicted = {k for k, v in groups.items() if len(v) > 1}
    flagged = {(f["attribute"], f["qualifier"] or "") for f in (report or {}).get("findings", [])
               if f["subject"] == subject and f["label"] == "contradiction"}

    def status(r: dict) -> str:
        k = (r["attribute"], r["측정 대상"])
        if k in flagged:
            return "⚠ 충돌"
        if k in conflicted:
            return "△ 값 다름(변화·보류)"
        return "✔ 일치"

    c1, c2, c3 = st.columns(3)
    c1.metric("추출한 사실", len(rows))
    c2.metric("항목", len(groups))
    c3.metric("충돌 항목", len({k for k in groups if k in flagged}))

    st.subheader("항목별")
    by_item = []
    for (attr, q), values in sorted(groups.items()):
        sample = next(r for r in rows if (r["attribute"], r["측정 대상"]) == (attr, q))
        vals = []
        for r in rows:
            if (r["attribute"], r["측정 대상"]) == (attr, q) and r["값"] not in vals:
                vals.append(r["값"])
        by_item.append({"상태": status(sample), "항목": sample["항목"], "측정 대상": q,
                        "적힌 값": " / ".join(vals), "등장 횟수": sum(
                            1 for r in rows if (r["attribute"], r["측정 대상"]) == (attr, q))})
    st.dataframe(by_item, hide_index=True, width="stretch")

    st.subheader("등장 위치 타임라인")
    timeline = sorted(rows, key=lambda r: (r["_seq"], r["줄"]))
    st.dataframe([{"상태": status(r), "위치": r["위치"], "항목": r["항목"], "측정 대상": r["측정 대상"],
                   "값": r["값"], "추출 신뢰도": r["추출 신뢰도"], "근거 문장": r["근거 문장"]} for r in timeline],
                 hide_index=True, width="stretch")


# ---------------------------------------------------------------- 레이아웃

def sidebar() -> None:
    with st.sidebar:
        st.markdown(f"### 📖 문서 일관성 검사기\n<span style='color:{C['low']}'>v{__version__} · 시험판</span>",
                    unsafe_allow_html=True)
        st.radio("화면", list(PAGES), format_func=PAGES.get, key="page", label_visibility="collapsed")
        st.divider()
        st.markdown("**보기 설정**")
        st.selectbox("민감도", list(SENSITIVITY), key="sensitivity",
                     help="신뢰도가 낮은 항목은 '낮음(확인 필요)'로 따로 표시합니다.")
        pack_id = (st.session_state.report or {}).get("pack", {}).get("id", "resume")
        pack = builtin_pack(pack_id)
        st.multiselect("탐지 유형", [a.id for a in pack.attributes],
                       format_func=lambda a: pack.attribute(a).label, key="attr_filter",
                       placeholder="전체")
        st.divider()
        st.button("처음부터 다시", on_click=reset, width="stretch")
        st.caption("결과는 이 창을 닫으면 사라집니다. 문서는 저장하지 않습니다.")


def main() -> None:
    st.set_page_config(page_title="문서 일관성 검사기", page_icon="📖", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    init_state()
    sidebar()
    {"new": page_new, "report": page_report, "facts": page_facts}[st.session_state.page]()


main()
