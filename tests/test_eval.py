"""3단계: 평가 하니스 (불일치 삽입 · 지표 계산 · CSV)."""

import random
from pathlib import Path

import pytest

from edit_document.evaluation import load_gold, make_trials, run_trials, summarize, to_frames
from edit_document.evaluation.inject import mutate_value
from edit_document.normalize import normalize_value
from edit_document.packs import builtin_pack
from edit_document.rules import RuleExtractor, RuleJudge

SET1 = Path(__file__).parent.parent / "eval" / "corpus" / "resume" / "set1"


@pytest.fixture(scope="module")
def pack():
    return builtin_pack("resume")


def _corpus():
    files = sorted(SET1.glob("*.txt"))
    return [p.read_text(encoding="utf-8") for p in files], [p.stem for p in files]


def _engines():
    return RuleExtractor(), RuleJudge()


@pytest.mark.parametrize("value,vtype", [
    ("3개월", "duration"), ("석 달", "duration"), ("30%", "percent"), ("5명", "quantity"), ("4인", "quantity"),
])
def test_mutation_is_clearly_different(pack, value, vtype):
    attr = next(a for a in pack.attributes if a.value_type == vtype)
    rng = random.Random(0)
    for _ in range(20):
        new = mutate_value(value, vtype, rng)
        assert new and normalize_value(new, attr, pack) != normalize_value(value, attr, pack)


def test_text_mutation_uses_observed_values():
    assert mutate_value("팀장", "text", random.Random(0), ["팀장", "팀원"]) == "팀원"
    assert mutate_value("팀장", "text", random.Random(0), ["팀장"]) is None


def test_gold_file_is_valid(pack):
    texts, labels = _corpus()
    gold = load_gold(SET1 / "gold.yaml")
    trials = make_trials(texts, labels, pack, RuleExtractor(), 10, seed=1, gold=gold)
    assert trials[0].injection is None and len(trials) == 11
    for t in trials[1:]:
        inj = t.injection
        changed = t.texts[inj.doc_index]
        assert changed[inj.value_start:inj.value_end] == inj.new
        # 바뀐 문서 외에는 그대로
        assert sum(a != b for a, b in zip(t.texts, trials[0].texts)) == 1


def test_gold_value_not_found(pack, tmp_path):
    texts, labels = _corpus()
    bad = tmp_path / "gold.yaml"
    bad.write_text("facts:\n  - {doc: resume_a, subject: X, attribute: period, value: 99개월}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        make_trials(texts, labels, pack, RuleExtractor(), 3, gold=load_gold(bad))


def test_run_and_summarize(pack, tmp_path):
    texts, labels = _corpus()
    gold = load_gold(SET1 / "gold.yaml")
    trials = make_trials(texts, labels, pack, RuleExtractor(), 8, seed=3, gold=gold)
    results, baseline = run_trials(trials, pack, _engines, gold)
    s = summarize(results, baseline, "rules", "resume")
    assert s["injected"] == 8
    assert 0 <= s["recall"] <= 1 and s["cost_usd"] == 0.0
    detail, by_attr, summary_df = to_frames(results, s)
    assert len(detail) == 8 and set(by_attr.columns) >= {"attribute", "recall"}
    summary_df.to_csv(tmp_path / "s.csv", index=False)
    assert (tmp_path / "s.csv").read_text(encoding="utf-8").startswith("domain,engine")


def test_missed_injection_is_counted(pack):
    """추출기가 아무것도 못 찾으면 탐지율 0 (gold 모드는 추출기 결과와 무관하게 삽입한다)."""
    from edit_document.engines import Extractor

    class Blind(Extractor):
        name = "blind"

        def extract(self, doc, p):
            return []

    texts, labels = _corpus()
    gold = load_gold(SET1 / "gold.yaml")
    trials = make_trials(texts, labels, pack, Blind(), 5, seed=0, gold=gold)
    results, _ = run_trials(trials, pack, lambda: (Blind(), RuleJudge()), gold)
    s = summarize(results, 0, "blind", "resume")
    assert s["recall"] == 0.0 and s["precision"] is None


def test_false_positive_is_counted(pack):
    """깨끗한 묶음에서 원래 없는 모순을 알리면 gold 모드에서는 오탐으로 센다."""
    from edit_document.engines import Extractor
    from edit_document.models import Fact

    class Noisy(Extractor):
        name = "noisy"

        def extract(self, doc, p):
            facts = RuleExtractor().extract(doc, p)
            sent = next(doc.sentences())
            facts.append(Fact("가짜", "role", doc.document.doc_id, sent.location, sent.text))  # 문서마다 다른 값
            return facts

    texts, labels = _corpus()
    gold = load_gold(SET1 / "gold.yaml")
    trials = make_trials(texts, labels, pack, RuleExtractor(), 3, seed=0, gold=gold)
    results, baseline = run_trials(trials, pack, lambda: (Noisy(), RuleJudge()), gold)
    assert baseline > 0
    assert all(r.false_positives > 0 for r in results)
