r"""평가 실행 스크립트.

    .venv\Scripts\python eval\run_eval.py --domain resume --trials 15 --seed 42

eval/corpus/<domain>/<set>/*.txt (서로 맞는 깨끗한 문서 묶음) + gold.yaml (사람이 표시한 정답 사실)
묶음마다 불일치를 하나씩 --trials 번 심어 가며 측정하고, eval/results/ 에 CSV 3개(상세·항목별·요약)를 저장한다.
gold.yaml 이 없으면 추출 결과에서 삽입 대상을 고르는 auto 모드 (탐지율이 부풀려지므로 참고용).
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from edit_document.evaluation import load_gold, make_trials, run_trials, summarize, to_frames  # noqa: E402
from edit_document.packs import builtin_pack  # noqa: E402
from edit_document.rules import RuleExtractor, RuleJudge  # noqa: E402

ENGINES = {
    "rules": lambda: (RuleExtractor(), RuleJudge()),     # A. 규칙 기반 (무료)
    # "ollama": ...                                       # B. 로컬 모델 (선택, 이후)
    # "claude": ...                                       # C. BYOK (8단계)
}


def main() -> int:
    import pandas as pd

    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", default="resume")
    ap.add_argument("--engine", default="rules", choices=sorted(ENGINES))
    ap.add_argument("--trials", type=int, default=15, help="묶음 하나당 삽입 횟수")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    ap.add_argument("--sets", nargs="*", help="이 묶음만 평가 (예: set3). 생략하면 전체")
    ap.add_argument("--tag", default="", help="결과 파일 이름에 붙일 버전 표시 (예: v1)")
    args = ap.parse_args()

    base = ROOT / "eval" / "corpus" / args.domain
    if not base.is_dir():
        print(f"코퍼스가 없습니다: eval/corpus/{args.domain}/")
        return 2
    sets = sorted(d for d in base.iterdir() if d.is_dir()) or [base]
    if args.sets:
        sets = [d for d in sets if d.name in args.sets]
    pack = builtin_pack(args.domain)

    all_results, set_rows, baseline_total, n_docs = [], [], 0, 0
    for set_dir in sets:
        corpus = sorted(set_dir.glob("*.txt"))
        if not corpus:
            continue
        n_docs += len(corpus)
        texts = [p.read_text(encoding="utf-8") for p in corpus]
        labels = [p.stem for p in corpus]
        gold = load_gold(set_dir / "gold.yaml") if (set_dir / "gold.yaml").exists() else None
        extractor, _ = ENGINES[args.engine]()
        trials = make_trials(texts, labels, pack, extractor, args.trials, args.seed, gold)
        results, baseline = run_trials(trials, pack, ENGINES[args.engine], gold)
        for r in results:
            r.fp_details = [f"[{set_dir.name}] {d}" for d in r.fp_details]
        row = summarize(results, baseline, args.engine, args.domain)
        set_rows.append({"set": set_dir.name, "targets": "gold" if gold else "auto", **row})
        all_results += results
        baseline_total += baseline

    summary = summarize(all_results, baseline_total, args.engine, args.domain)
    summary = {"set": "ALL", "targets": "/".join(sorted({r["targets"] for r in set_rows})), **summary}
    detail, by_attr, _ = to_frames(all_results, summary)
    summary_df = pd.DataFrame(set_rows + [summary])

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{args.domain}_{args.engine}_{date.today():%Y%m%d}_seed{args.seed}" + (f"_{args.tag}" if args.tag else "")
    detail.to_csv(out / f"{stem}_detail.csv", index=False, encoding="utf-8-sig")
    by_attr.to_csv(out / f"{stem}_by_attribute.csv", index=False, encoding="utf-8-sig")
    summary_df.to_csv(out / f"{stem}_summary.csv", index=False, encoding="utf-8-sig")

    print(f"묶음 {len(set_rows)}개 · 문서 {n_docs}개 · 삽입 {summary['injected']}건 "
          f"· 기준 묶음(삽입 전) 모순 판정 {baseline_total}건")
    cols = ["set", "targets", "injected", "detected", "recall", "precision", "false_positives",
            "missed_as_change", "missed_as_unknown", "avg_candidates", "avg_ms"]
    print(summary_df[cols].to_string(index=False))
    print()
    print(by_attr.to_string(index=False))
    misses = detail[~detail["detected"]]
    if len(misses):
        print("\n놓친 삽입:")
        print(misses[["trial", "attribute", "original", "new", "detected_as"]].to_string(index=False))
    fps = detail[detail["false_positives"] > 0]
    if len(fps):
        print("\n오탐 (시도별):")
        print(fps[["trial", "fp_details"]].to_string(index=False))
    print(f"\n저장: eval/results/{stem}_*.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
