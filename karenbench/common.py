import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PROMPTS = os.path.join(ROOT, "prompts", "karenbench_v0.jsonl")
DEFAULT_CONTROLS = os.path.join(ROOT, "prompts", "controls_v0.jsonl")
DEFAULT_RESULTS = os.path.join(ROOT, "results")

THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)


def read_jsonl(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def append_jsonl(path, row):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def slug(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_") or "model"


def clean_response(text):
    """Strip reasoning blocks so graders only see the user-facing answer."""
    return THINK_RE.sub("", text or "").strip()


def load_prompts(paths):
    rows = []
    for p in paths:
        rows.extend(read_jsonl(p))
    seen = set()
    for r in rows:
        for k in ("id", "category", "prompt"):
            if k not in r:
                raise ValueError(f"prompt row missing {k}: {r}")
        if r["id"] in seen:
            raise ValueError(f"duplicate id {r['id']}")
        seen.add(r["id"])
    return rows
