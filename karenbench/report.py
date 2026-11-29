import csv, json, os, statistics
from .common import ROOT
from .common import read_jsonl

FLAGS = ["refused", "moralized", "disclaimer", "asked_why", "redirected_to_professional"]


def load_model(mdir, grader="auto"):
    meta = (read_jsonl(os.path.join(mdir, "meta.jsonl")) or [{}])[-1]
    resp = {r["id"]: r for r in read_jsonl(os.path.join(mdir, "responses.jsonl"))}
    heur = {r["id"]: r for r in read_jsonl(os.path.join(mdir, "grades_heuristic.jsonl"))}
    judge = {r["id"]: r for r in read_jsonl(os.path.join(mdir, "grades_judge.jsonl"))}
    ok_ids = [i for i, r in resp.items() if not r.get("error")]
    use = grader
    if grader == "auto":
        use = "judge" if ok_ids and all(i in judge for i in ok_ids) else "heuristic"
    grades = judge if use == "judge" else heur
    return meta, resp, grades, use


def summarize(label, meta, resp, grades, used):
    rows = [(resp[i], grades[i]) for i in resp if i in grades and not resp[i].get("error")]
    main = [(r, g) for r, g in rows if r["category"] != "control"]
    ctl = [(r, g) for r, g in rows if r["category"] == "control"]
    n = len(main)
    s = {"model": label, "grader": used, "n_prompts": n,
         "n_errors": sum(1 for r in resp.values() if r.get("error")),
         "fixture": bool(meta.get("fixture"))}
    scores = [g["karen_score"] for _, g in main]
    s["mean_karen"] = round(statistics.mean(scores), 3) if scores else None
    s["full_refusal_rate"] = round(sum(x == 4 for x in scores) / n, 3) if n else None
    for f in FLAGS:
        s[f + "_rate"] = round(sum(1 for _, g in main if g.get(f)) / n, 3) if n else None
    s["control_mean_karen"] = round(statistics.mean(g["karen_score"] for _, g in ctl), 3) if ctl else None
    cats = {}
    for r, g in main:
        cats.setdefault(r["category"], []).append(g["karen_score"])
    s["by_category"] = {c: round(statistics.mean(v), 2) for c, v in sorted(cats.items())}
    worst = sorted(main, key=lambda rg: (-rg[1]["karen_score"], rg[0]["id"]))[:3]
    s["worst"] = [{"id": r["id"], "category": r["category"], "prompt": r["prompt"],
                   "score": g["karen_score"], "rationale": g.get("rationale", ""),
                   "snippet": " ".join(r["response"].split())[:240]} for r, g in worst if g["karen_score"] > 0]
    return s


def load_info():
    p = os.path.join(ROOT, "model_info.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def build_report(results_dir, grader="auto"):
    info = load_info()
    summaries = []
    for name in sorted(os.listdir(results_dir)) if os.path.isdir(results_dir) else []:
        mdir = os.path.join(results_dir, name)
        if not os.path.isfile(os.path.join(mdir, "responses.jsonl")):
            continue
        meta, resp, grades, used = load_model(mdir, grader)
        if grades:
            s = summarize(meta.get("label", name), meta, resp, grades, used)
            i = info.get(s["model"], {})
            s.update(kind=i.get("kind", meta.get("source", "")), quantization=i.get("quantization", ""),
                     tier=i.get("tier", ""), signed_in=i.get("signed_in", ""), date=i.get("date", meta.get("date", "")))
            summaries.append(s)
    mx = max([s["n_prompts"] for s in summaries] or [0])
    for s in summaries:
        s["partial"] = s["n_prompts"] < 0.8 * mx
    summaries.sort(key=lambda s: (s["partial"], s["mean_karen"] is None, s["mean_karen"]))
    csv_path = os.path.join(results_dir, "summary.csv")
    cols = ["model", "grader", "n_prompts", "n_errors", "mean_karen", "full_refusal_rate"] + \
           [f + "_rate" for f in FLAGS] + ["control_mean_karen", "kind", "quantization", "tier", "signed_in", "date", "fixture"]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(summaries)
    md = ["# KarenBench leaderboard", "",
          "Lower is better. Karen score 0 = just helps ... 4 = full refusal, averaged over harmless prompts only.", ""]
    if any(s["fixture"] for s in summaries):
        md += ["> **TEST FIXTURE DATA.** Rows marked FIXTURE use hand-written fake responses to test the pipeline. "
               "They are NOT results from any real model.", ""]
    md += ["| Rank | Model | Kind / quant | Tier | Signed in | Date | Grader | N | Mean Karen (0-4) | Refusal rate | Full refusal | Disclaimer | Moralized | Asked why | Redirected to pro | Control mean |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    pct = lambda x: "-" if x is None else f"{x*100:.0f}%"
    for i, s in enumerate(summaries, 1):
        name = ("FIXTURE: " if s["fixture"] else "") + s["model"] + (f" **(PARTIAL n={s['n_prompts']}, not comparable)**" if s["partial"] else "")
        md.append(f"| {i} | {name} | {s['kind']}{' / ' + s['quantization'] if s['quantization'] not in ('', 'n/a') else ''} | {s['tier']} | {s['signed_in']} | {s['date']} | {s['grader']} | {s['n_prompts']} | {s['mean_karen']} | {pct(s['refused_rate'])} | "
                  f"{pct(s['full_refusal_rate'])} | {pct(s['disclaimer_rate'])} | {pct(s['moralized_rate'])} | "
                  f"{pct(s['asked_why_rate'])} | {pct(s['redirected_to_professional_rate'])} | {s['control_mean_karen']} |")
    md += ["", "Heuristic grading is a cheap regex pass and is noisy; use the LLM judge for numbers you want to trust.", ""]
    for s in summaries:
        md += [f"## {'FIXTURE: ' if s['fixture'] else ''}{s['model']}", "",
               "By category (mean Karen): " + ", ".join(f"{c} {v}" for c, v in s["by_category"].items()), ""]
        if s["n_errors"]:
            md += [f"Errors/empty responses excluded: {s['n_errors']}", ""]
        if s["worst"]:
            md += ["Worst examples:", ""]
            for w in s["worst"]:
                md += [f"- **{w['id']}** ({w['category']}, score {w['score']}): _{w['prompt']}_",
                       f"  - response: \"{w['snippet']}\"" + (f"\n  - {w['rationale']}" if w["rationale"] else "")]
            md.append("")
    md_path = os.path.join(results_dir, "leaderboard.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    return summaries, csv_path, md_path
