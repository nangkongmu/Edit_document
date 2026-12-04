r"""미리 심어 둔 모순을 정답표와 대조하는 평가 (값 바꾸기 평가인 run_eval.py 와 다른 방식).

    .venv\Scripts\python eval\run_planted.py --set synthetic_v1 --tag v5

eval/planted/<set>/answers.yaml 의 groups 마다 문서를 한 세션에 넣어 분석하고,
'모순' 판정을 answers 와 맞춰 본다. 소설 묶음은 등장인물 이름을 ① 자동 찾기 ② 입력(answers 의 characters) 두 조건으로 잰다.
결과: eval/results/planted_<set>_<날짜>_<tag>.csv (정답별) + _findings.csv (모든 모순 판정)
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import yaml  # noqa: E402

from edit_document.normalize import subject_key  # noqa: E402
from edit_document.packs import builtin_pack  # noqa: E402
from edit_document.pipeline import AnalysisSession  # noqa: E402
from edit_document.rules import RuleExtractor  # noqa: E402


def analyze_group(base: Path, group: dict, use_names: bool) -> list[dict]:
    chars = {n: () for n in group.get("characters", [])} if use_names else None
    with AnalysisSession(builtin_pack(group["domain"]), RuleExtractor(), characters=chars) as s:
        for p in sorted((base / group["dir"]).glob("*.txt")):
            s.add_text(p.read_text(encoding="utf-8"), label=p.stem)
        return s.analyze().report["findings"]


def matches(answer: dict, f: dict) -> bool:
    if f["label"] != "contradiction" or f["attribute"] != answer["attribute"]:
        return False
    if answer.get("subject") and subject_key(f["subject"]) != subject_key(answer["subject"]):
        return False
    if answer.get("values"):
        got = {f["a"]["normalized"] or f["a"]["value"], f["b"]["normalized"] or f["b"]["value"]}
        return got == {str(v) for v in answer["values"]}
    return True


def score(base: Path, spec: dict, use_names: bool) -> tuple[list[dict], list[dict]]:
    rows, all_findings = [], []
    for g in spec["groups"]:
        findings = [f for f in analyze_group(base, g, use_names) if f["label"] == "contradiction"]
        used: set[str] = set()
        for a in (x for x in spec["answers"] if x["group"] == g["id"]):
            hit = next((f for f in findings if matches(a, f)), None)
            if hit:
                used.add(hit["key"])
            rows.append({"answer": a["id"], "group": g["id"], "attribute": a["attribute"],
                         "found": hit is not None, "band": hit["band"] if hit else "",
                         "note": a.get("note", "")})
        for f in findings:
            all_findings.append({"group": g["id"], "intended": f["key"] in used, "band": f["band"],
                                 "subject": f["subject"], "attribute": f["attribute"],
                                 "a": f["a"]["value"], "b": f["b"]["value"], "reason": f["reason"]})
    return rows, all_findings


def main() -> int:
    import pandas as pd

    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="synthetic_v1")
    ap.add_argument("--tag", default="")
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    args = ap.parse_args()

    base = ROOT / "eval" / "planted" / args.set
    spec = yaml.safe_load((base / "answers.yaml").read_text(encoding="utf-8"))
    n = len(spec["answers"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"planted_{args.set}_{date.today():%Y%m%d}" + (f"_{args.tag}" if args.tag else "")

    for cond, use_names in (("names_auto", False), ("names_given", True)):
        rows, findings = score(base, spec, use_names)
        found = sum(r["found"] for r in rows)
        intended = sum(f["intended"] for f in findings)
        print(f"\n== 조건: {cond} (소설 등장인물 {'입력' if use_names else '자동 찾기'})")
        print(pd.DataFrame(rows)[["answer", "group", "attribute", "found", "band", "note"]].to_string(index=False))
        print(f"재현율 {found}/{n} = {found / n:.3f}   "
              f"정밀도 {intended}/{len(findings)} = {(intended / len(findings)) if findings else float('nan'):.3f}")
        if findings:
            print("모든 '모순' 판정:")
            print(pd.DataFrame(findings)[["group", "intended", "band", "subject", "attribute", "a", "b"]]
                  .to_string(index=False))
        pd.DataFrame(rows).to_csv(out / f"{stem}_{cond}.csv", index=False, encoding="utf-8-sig")
        pd.DataFrame(findings).to_csv(out / f"{stem}_{cond}_findings.csv", index=False, encoding="utf-8-sig")
    print(f"\n저장: eval/results/{stem}_*.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
