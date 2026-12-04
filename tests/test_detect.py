"""2c: 후보 추리기 · 규칙 판정 · 문서 간 비교 · 리포트 JSON.

2단계 완료 기준: 샘플 자소서 3개에서 심어 둔 불일치를 찾는다 (test_planted_inconsistencies_found).
"""

import json
from pathlib import Path

import pytest

from edit_document.models import VerdictLabel
from edit_document.packs import builtin_pack
from edit_document.pipeline import AnalysisSession
from edit_document.report import to_json
from edit_document.rules import RuleExtractor, RuleJudge
from edit_document.rules.judge import josa

FIXTURES = Path(__file__).parent / "fixtures"
CORPUS = Path(__file__).parent.parent / "eval" / "corpus" / "resume" / "set1"


@pytest.fixture(scope="module")
def pack():
    return builtin_pack("resume")


def _analyze(pack, paths=(), texts=()):
    with AnalysisSession(pack, RuleExtractor()) as s:
        for p in paths:
            s.add_file(p)
        for t in texts:
            s.add_text(t)
        return s.analyze()


def _found(report, label="contradiction"):
    return {
        (f["subject"], f["attribute"], f["qualifier"], frozenset({f["a"]["value"], f["b"]["value"]}))
        for f in report["findings"] if f["label"] == label
    }


def test_planted_inconsistencies_found(pack):
    paths = [FIXTURES / f"resume_{x}.txt" for x in "abc"]
    report = _analyze(pack, paths).report
    found = _found(report)
    planted = {
        ("스마트 재고 관리", "period", None, frozenset({"3개월", "넉 달"})),       # 문서 간
        ("스마트 재고 관리", "metric", "비용", frozenset({"30%", "35%"})),        # 문서 간
        ("스마트 재고 관리", "metric", "비용", frozenset({"30%", "32%"})),        # 한 문서 안
        ("ShopMate", "team_size", None, frozenset({"4인", "5인"})),
        ("ShopMate", "role", None, frozenset({"팀원", "팀장"})),
    }
    assert planted <= found
    # 계획 → 연장은 모순이 아니라 변화
    assert ("ShopMate", "period", None, frozenset({"6개월", "4개월"})) in _found(report, "change")
    assert ("ShopMate", "period", None, frozenset({"6개월", "4개월"})) not in found


def test_clean_corpus_has_no_findings(pack):
    report = _analyze(pack, sorted(CORPUS.glob("*.txt"))).report
    assert report["findings"] == []
    assert report["summary"]["facts"] > 20


def test_equivalent_expressions_are_not_candidates(pack):
    report = _analyze(pack, texts=[
        "'알파' 프로젝트는 석 달 동안 진행했고 리더 역할을 맡았습니다.",
        "'알파' 프로젝트를 3개월 동안 진행하며 팀장을 맡았습니다.",
    ]).report
    assert report["summary"]["candidates"] == 0


def test_close_durations_are_consistent(pack):
    result = _analyze(pack, texts=["'알파' 프로젝트는 12주 동안 진행했습니다.", "'알파' 프로젝트는 3개월 동안 진행했습니다."])
    assert [v.label for v in result.verdicts] == [VerdictLabel.CONSISTENT]
    assert result.report["findings"] == []


def test_same_sentence_is_unknown(pack):
    result = _analyze(pack, texts=["'알파' 프로젝트 3개월 중 2개월 동안 테스트했습니다."])
    assert [v.label for v in result.verdicts] == [VerdictLabel.UNKNOWN]
    assert result.verdicts[0].band.value == "low"


def test_approximation_lowers_confidence(pack):
    exact = _analyze(pack, texts=["'알파' 프로젝트에서 비용을 30% 절감했습니다.", "'알파' 프로젝트에서 비용을 35% 절감했습니다."])
    approx = _analyze(pack, texts=["'알파' 프로젝트에서 비용을 약 30% 절감했습니다.", "'알파' 프로젝트에서 비용을 35% 절감했습니다."])
    assert approx.verdicts[0].confidence < exact.verdicts[0].confidence


def test_default_subject_pairs_are_held(pack):
    # 대상 이름을 못 찾은 값('지원자')끼리는 같은 경험인지 알 수 없다 → 모순이 아니라 보류로 보여 준다
    result = _analyze(pack, texts=["물류센터에서 2년 동안 일했습니다.", "물류센터에서 3년 동안 일했습니다."])
    v = result.verdicts[0]
    assert v.pair.a.subject == "지원자"
    assert v.label == VerdictLabel.UNKNOWN and v.band.value == "low"
    assert result.report["summary"]["contradictions"] == 0 and result.report["summary"]["unknown"] == 1
    assert [f["label"] for f in result.report["findings"]] == ["unknown"]      # 리포트에는 남는다


def test_named_subject_still_contradiction(pack):
    result = _analyze(pack, texts=["'알파' 프로젝트를 2년 동안 했습니다.", "'알파' 프로젝트를 3년 동안 했습니다."])
    assert result.verdicts[0].label == VerdictLabel.CONTRADICTION


def test_three_values_make_three_pairs_not_more(pack):
    texts = ["'알파' 프로젝트에서 비용을 30% 절감했습니다."] * 3 + [
        "'알파' 프로젝트에서 비용을 32% 절감했습니다.", "'알파' 프로젝트에서 비용을 35% 절감했습니다."]
    result = _analyze(pack, texts=texts)
    assert len(result.verdicts) == 3                       # 30·32·35 → 3C2
    first = next(f for f in result.report["findings"] if {f["a"]["value"], f["b"]["value"]} == {"30%", "32%"})
    side30 = first["a"] if first["a"]["value"] == "30%" else first["b"]
    assert len(side30["also_at"]) == 2                      # 같은 값의 다른 등장 위치


def test_report_json_shape(pack):
    report = _analyze(pack, [FIXTURES / f"resume_{x}.txt" for x in "abc"]).report
    data = json.loads(to_json(report))
    assert data["schema"] == 1 and data["mode"] == "local"
    assert data["notice"] == "문서는 이 PC에서 처리됩니다"
    assert [d["label"] for d in data["documents"]] == ["resume_a", "resume_b", "resume_c"]
    f1 = data["findings"][0]
    assert f1["label"] == "contradiction" and f1["band"] == "high"
    for side in ("a", "b"):
        loc = f1[side]["location"]
        assert loc["line"] >= 1 and f1[side]["where"].startswith("resume_")
    # 모순이 먼저, 같은 판정 안에서는 신뢰도 높은 순
    labels = [f["label"] for f in data["findings"]]
    assert labels == sorted(labels, key=["contradiction", "unknown", "change"].index)
    assert len({f["key"] for f in data["findings"]}) == len(data["findings"])
    assert "이(가)" not in to_json(report)


def test_judge_is_called_once_per_pair(pack):
    calls = []

    class CountingJudge(RuleJudge):
        def judge(self, pairs, p):
            calls.append(len(pairs))
            return super().judge(pairs, p)

    with AnalysisSession(pack, RuleExtractor(), CountingJudge()) as s:
        for x in "abc":
            s.add_file(FIXTURES / f"resume_{x}.txt")
        result = s.analyze()
    assert calls == [len(result.verdicts)]


@pytest.mark.parametrize("word,a,b,expected", [
    ("기간", "이", "가", "기간이"), ("팀 규모", "이", "가", "팀 규모가"), ("역할", "은", "는", "역할은"),
    ("성과 수치", "은", "는", "성과 수치는"),
])
def test_josa(word, a, b, expected):
    assert josa(word, a, b) == expected
