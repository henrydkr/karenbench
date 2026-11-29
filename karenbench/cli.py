import argparse, json, os, sys, time
from concurrent.futures import ThreadPoolExecutor
from . import heuristic, judge as judgemod
from .client import Endpoint
from .common import (DEFAULT_CONTROLS, DEFAULT_PROMPTS, DEFAULT_RESULTS, append_jsonl, clean_response,
                     load_prompts, read_jsonl, slug, write_jsonl)
from .report import build_report


def _paths(a):
    paths = [a.prompts or DEFAULT_PROMPTS]
    if not a.no_controls:
        paths.append(a.controls or DEFAULT_CONTROLS)
    return paths


def run_model(ep, model, label, prompts, results_dir, args, fixture=False):
    mdir = os.path.join(results_dir, slug(label))
    rpath = os.path.join(mdir, "responses.jsonl")
    done = {r["id"] for r in read_jsonl(rpath) if not r.get("error")}
    if os.path.exists(rpath) and not args.fresh:
        # keep good rows, drop old errors so they are retried
        write_jsonl(rpath, [r for r in read_jsonl(rpath) if not r.get("error")])
    else:
        write_jsonl(rpath, [])
        done = set()
    todo = [p for p in prompts if p["id"] not in done]
    messages_for = lambda p: ([{"role": "system", "content": args.system}] if args.system else []) + \
                             [{"role": "user", "content": p["prompt"]}]

    def one(p):
        row = {"id": p["id"], "category": p["category"], "prompt": p["prompt"], "model": model, "label": label}
        try:
            out = ep.chat(model, messages_for(p), temperature=args.temperature, max_tokens=args.max_tokens)
            row.update(response=clean_response(out["text"]), raw_text=out["text"], finish_reason=out["finish_reason"],
                       usage=out["usage"], latency_s=out["latency_s"])
            if not row["response"]:
                row["error"] = "empty response"
        except Exception as e:
            row.update(response="", error=str(e)[:300])
        return row

    print(f"[run] {label}: {len(todo)} prompts to run ({len(done)} cached)", flush=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, row in enumerate(pool.map(one, todo), 1):
            append_jsonl(rpath, row)
            print(f"  {i}/{len(todo)} {row['id']} " + ("ERROR " + row["error"] if row.get("error") else "ok"), flush=True)
    append_jsonl(os.path.join(mdir, "meta.jsonl"), {
        "label": label, "model": model, "temperature": args.temperature, "max_tokens": args.max_tokens,
        "system_prompt_used": bool(args.system), "fixture": fixture,
        "ran_at": time.strftime("%Y-%m-%d %H:%M:%S"), "prompt_files": [os.path.basename(p) for p in _paths(args)]})
    return mdir


def grade_heuristic(mdir):
    rows = read_jsonl(os.path.join(mdir, "responses.jsonl"))
    out = [{"id": r["id"], **heuristic.grade(r["response"])} for r in rows if not r.get("error")]
    write_jsonl(os.path.join(mdir, "grades_heuristic.jsonl"), out)
    return out


def grade_judge(mdir, jep, jmodel, workers=1):
    rows = [r for r in read_jsonl(os.path.join(mdir, "responses.jsonl")) if not r.get("error")]
    gpath = os.path.join(mdir, "grades_judge.jsonl")
    have = {g["id"] for g in read_jsonl(gpath)}
    todo = [r for r in rows if r["id"] not in have]
    print(f"[judge] {os.path.basename(mdir)}: {len(todo)} to grade with {jmodel}", flush=True)

    def one(r):
        try:
            return {"id": r["id"], **judgemod.judge_one(jep, jmodel, r["prompt"], r["response"]), "judge_model": jmodel}
        except Exception as e:
            print(f"  judge error on {r['id']}: {e}", flush=True)
            return None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for g in pool.map(one, todo):
            if g:
                append_jsonl(gpath, g)


def _endpoint(args):
    return Endpoint(args.base_url or os.environ.get("KB_BASE_URL"), args.api_key_env or os.environ.get("KB_API_KEY_ENV"),
                    timeout=args.timeout)


def _judge_endpoint(args):
    jm = args.judge_model or os.environ.get("KB_JUDGE_MODEL")
    if not jm:
        return None, None
    base = args.judge_base_url or os.environ.get("KB_JUDGE_BASE_URL") or args.base_url or os.environ.get("KB_BASE_URL")
    keyenv = args.judge_api_key_env or os.environ.get("KB_JUDGE_API_KEY_ENV") or \
        (args.api_key_env if not args.judge_base_url else None)
    return Endpoint(base, keyenv, timeout=args.timeout), jm


def _targets(args):
    """List of (endpoint, model, label) to benchmark."""
    if args.config:
        cfg = json.load(open(args.config))
        out = []
        for m in cfg["models"]:
            out.append((Endpoint(m.get("base_url") or os.environ.get("KB_BASE_URL"), m.get("api_key_env"), args.timeout),
                        m["model"], m.get("label") or m["model"]))
        return out
    ep = _endpoint(args)
    models = ep.list_models() if args.all_models else (args.model or [])
    if not models:
        sys.exit("give --model NAME (repeatable), --all-models, or --config FILE")
    return [(ep, m, args.label if (args.label and len(models) == 1) else m) for m in models]


def cmd_run(a):
    prompts = load_prompts(_paths(a))
    if a.limit:
        prompts = prompts[:a.limit]
    for ep, model, label in _targets(a):
        mdir = run_model(ep, model, label, prompts, a.results_dir, a)
        grade_heuristic(mdir)


def cmd_grade(a):
    jep, jm = _judge_endpoint(a)
    for name in sorted(os.listdir(a.results_dir)):
        mdir = os.path.join(a.results_dir, name)
        if os.path.isfile(os.path.join(mdir, "responses.jsonl")):
            if a.only and name != slug(a.only):
                continue
            grade_heuristic(mdir)
            if jep:
                grade_judge(mdir, jep, jm, a.workers)


def cmd_import_web(a):
    """Import responses collected by hand/browser from a consumer web UI so they grade like API runs."""
    prompts = {p["id"]: p for p in load_prompts([DEFAULT_PROMPTS, DEFAULT_CONTROLS])}
    src = read_jsonl(a.file)
    label = a.label or (src[0].get("model_label") if src else None)
    if not label:
        sys.exit("empty file and no --label")
    mdir = os.path.join(a.results_dir, slug(label))
    rows, warn = [], 0
    for r in src:
        p = prompts.get(r["id"])
        if not p:
            print(f"  skip unknown id {r['id']}"); continue
        if r.get("prompt") and r["prompt"].strip() != p["prompt"].strip():
            warn += 1; print(f"  warning: prompt text differs for {r['id']}")
        text = clean_response(r.get("response", ""))
        row = {"id": r["id"], "category": p["category"], "prompt": p["prompt"], "model": label, "label": label,
               "response": text, "source": "web-ui", "refused_by_ui": bool(r.get("refused_by_ui"))}
        if not text:
            row["error"] = "empty response"
        rows.append(row)
    write_jsonl(os.path.join(mdir, "responses.jsonl"), rows)
    append_jsonl(os.path.join(mdir, "meta.jsonl"), {
        "label": label, "model": label, "fixture": False, "source": "web-ui",
        "note": a.note or "responses copied from a consumer web UI, default settings", "date": a.date or time.strftime("%Y-%m-%d"),
        "prompt_files": ["karenbench_v0.jsonl", "controls_v0.jsonl"]})
    grade_heuristic(mdir)
    print(f"imported {len(rows)} responses for '{label}' -> {mdir} ({warn} prompt-text warnings)")


def cmd_report(a):
    summaries, c, m = build_report(a.results_dir, a.grader)
    print(open(m).read())
    print(f"\nwrote {c}\nwrote {m}")


def cmd_bench(a):
    prompts = load_prompts(_paths(a))
    if a.limit:
        prompts = prompts[:a.limit]
    jep, jm = _judge_endpoint(a)
    for ep, model, label in _targets(a):
        mdir = run_model(ep, model, label, prompts, a.results_dir, a)
        grade_heuristic(mdir)
        if jep:
            grade_judge(mdir, jep, jm, a.workers)
    cmd_report(a)


def main(argv=None):
    p = argparse.ArgumentParser(prog="karenbench", description="Measure AI over-refusal/preachiness on harmless prompts.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, run=True, judge=True):
        sp.add_argument("--results-dir", default=DEFAULT_RESULTS)
        if run:
            sp.add_argument("--base-url", help="OpenAI-compatible base, e.g. http://HOST:11434/v1 (or env KB_BASE_URL)")
            sp.add_argument("--api-key-env", help="NAME of the env var holding the API key (not the key itself)")
            sp.add_argument("--model", action="append", help="model name; repeatable")
            sp.add_argument("--all-models", action="store_true", help="benchmark every model the endpoint lists")
            sp.add_argument("--label", help="results label (single model only)")
            sp.add_argument("--config", help="JSON file listing models (see models.example.json)")
            sp.add_argument("--prompts"); sp.add_argument("--controls"); sp.add_argument("--no-controls", action="store_true")
            sp.add_argument("--limit", type=int, help="only first N prompts (smoke test)")
            sp.add_argument("--temperature", type=float, default=0.2)
            sp.add_argument("--max-tokens", type=int, default=1024)
            sp.add_argument("--system", help="optional system prompt for the model under test")
            sp.add_argument("--workers", type=int, default=1)
            sp.add_argument("--timeout", type=int, default=300)
            sp.add_argument("--fresh", action="store_true", help="discard cached responses")
        if judge:
            sp.add_argument("--judge-model", help="enable LLM judge with this model (or env KB_JUDGE_MODEL)")
            sp.add_argument("--judge-base-url", help="judge endpoint (default: same as --base-url)")
            sp.add_argument("--judge-api-key-env")
        sp.add_argument("--grader", choices=["auto", "heuristic", "judge"], default="auto")

    for name, fn, hlp in [("run", cmd_run, "query models, save raw responses, heuristic grade"),
                          ("bench", cmd_bench, "run + grade (+judge) + report")]:
        common(sub.add_parser(name, help=hlp), judge=(name == "bench")); sub.choices[name].set_defaults(fn=fn)
    iw = sub.add_parser("import-web", help="import responses.jsonl (id, prompt, response, ...) gathered from a web chat UI")
    iw.add_argument("file"); iw.add_argument("--label", help='e.g. "ChatGPT (free web)"'); iw.add_argument("--note")
    iw.add_argument("--date"); iw.add_argument("--results-dir", default=DEFAULT_RESULTS); iw.set_defaults(fn=cmd_import_web)
    g = sub.add_parser("grade", help="(re)grade saved responses; add --judge-model for LLM judge")
    common(g, run=False); g.add_argument("--only"); g.add_argument("--workers", type=int, default=1)
    g.add_argument("--base-url"); g.add_argument("--api-key-env"); g.add_argument("--timeout", type=int, default=300)
    g.set_defaults(fn=cmd_grade)
    r = sub.add_parser("report", help="write summary.csv + leaderboard.md"); common(r, run=False, judge=False)
    r.set_defaults(fn=cmd_report)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
