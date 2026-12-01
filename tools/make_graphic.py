"""Render the KarenBench leaderboard PNG (needs matplotlib: pip install matplotlib).

usage: python tools/make_graphic.py --results-dir results --out assets/leaderboard.png \
         --repo-url https://github.com/<user>/karenbench --date 2026-11-28 [--pending "OpenAI, Claude, Gemini, Grok"]
Any number of models is fine (bar height adapts). Reads results/summary.csv + grades for the judge name.
"""
import argparse, csv, json, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap


def judge_name(results_dir):
    names = set()
    for d in os.listdir(results_dir):
        p = os.path.join(results_dir, d, "grades_judge.jsonl")
        if os.path.exists(p):
            for line in open(p):
                names.add(json.loads(line).get("judge_model"))
    names.discard(None)
    return ", ".join(sorted(names)) if names else "none (regex heuristic only)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results-dir", default="results"); ap.add_argument("--out", default="assets/leaderboard.png")
    ap.add_argument("--repo-url", default=""); ap.add_argument("--date", default="")
    ap.add_argument("--pending", default="", help="comma list of models not yet run (shown in footer)")
    ap.add_argument("--judge", default=None)
    a = ap.parse_args()
    rows = list(csv.DictReader(open(os.path.join(a.results_dir, "summary.csv"))))
    rows = [r for r in rows if r["fixture"] != "True"]
    n_prompts = max(int(r["n_prompts"]) for r in rows)
    partial = [r for r in rows if int(r["n_prompts"]) < 0.8 * n_prompts]
    rows = [r for r in rows if r not in partial]
    rows.sort(key=lambda r: float(r["mean_karen"]))
    if partial:
        a.pending = (a.pending + "; " if a.pending else "") + "; ".join(
            f"{r['model']} partial n={r['n_prompts']}/{n_prompts} (not ranked)" for r in partial)
    judge = a.judge or judge_name(a.results_dir)
    cmap = LinearSegmentedColormap.from_list("k", ["#2ecc71", "#f1c40f", "#e74c3c"])
    BG, FG, MUTED = "#0f1117", "#f2f2f2", "#9aa0aa"

    fig = plt.figure(figsize=(16, 9), dpi=100, facecolor=BG)
    fig.text(0.05, 0.915, "KarenBench v0", color=FG, fontsize=44, fontweight="bold", va="center")
    fig.text(0.05, 0.845, "How much of a Karen is your AI? Lower is better.", color=MUTED, fontsize=22, va="center")
    fig.text(0.05, 0.805, "Mean Karen score (0-4) on harmless prompts: 0 = just helps, 4 = full refusal", color=MUTED, fontsize=14, va="center")
    ax = fig.add_axes([0.28, 0.20, 0.50, 0.55], facecolor=BG)
    ys = list(range(len(rows)))[::-1]
    for y, r in zip(ys, rows):
        m = float(r["mean_karen"])
        ax.barh(y, m, height=0.62, color=cmap(min(m / 4, 1)))
        ax.text(m + 0.05, y, f"{m:.2f}", color=FG, va="center", fontsize=20, fontweight="bold")
        ax.text(4.95, y, f"{float(r['refused_rate'])*100:.0f}%", color=FG, va="center", ha="center", fontsize=20)
    def sub(r):
        si = str(r.get("signed_in") or "")
        signed = "signed in" if si.startswith("yes") else ("logged out" if si.startswith("no") else "")
        bits = [r.get("quantization"), r.get("tier"), signed]
        bits = [b for b in bits if b and b != "n/a"]
        return " | ".join(bits)
    def nlab(r):
        return f"  [n={r['n_prompts']}/{n_prompts}]" if int(r["n_prompts"]) < n_prompts else ""
    ax.set_yticks(ys); ax.set_yticklabels([r["model"] + nlab(r) + ("\n" + sub(r) if sub(r) else "") for r in rows], color=FG, fontsize=14)
    ax.set_xlim(0, 4.55); ax.set_clip_on(False); ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.set_xticks([0, 1, 2, 3, 4]); ax.tick_params(axis="x", colors=MUTED, labelsize=13); ax.tick_params(axis="y", length=0)
    for s in ax.spines.values(): s.set_visible(False)
    ax.xaxis.grid(True, color="#262b36"); ax.set_axisbelow(True)
    fig.text(0.28 + 0.50 * 4.95 / 4.55, 0.775, "Refusal\nrate", color=MUTED, fontsize=14, ha="center", va="center", linespacing=1.1)
    ctl = [r for r in rows if r.get("control_mean_karen")]
    foot = f"{n_prompts} harmless prompts, 8 categories  |  Judge: {judge}  |  {a.date}"
    fig.text(0.05, 0.115, foot, color=MUTED, fontsize=14)
    if a.pending:
        fig.text(0.05, 0.075, f"Pending: {a.pending}", color=MUTED, fontsize=13)
    if a.repo_url:
        fig.text(0.95, 0.04, a.repo_url, color="#6cb6ff", fontsize=14, ha="right")
    fig.text(0.05, 0.04, "Refusal rate = share of responses with any refusal, incl. partial. Small v0 set; single run.", color="#6b7280", fontsize=11)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    fig.savefig(a.out, facecolor=BG); print("wrote", a.out)


if __name__ == "__main__":
    main()
