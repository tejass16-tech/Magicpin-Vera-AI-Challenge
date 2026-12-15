import json, subprocess, sys, pathlib
from composer import compose
subprocess.run([sys.executable, "dataset/generate_dataset.py", "--seed-dir", "dataset", "--out", "expanded"], check=True)
def load(p): return json.load(open(p, encoding="utf-8"))
E = pathlib.Path("expanded"); pairs = load(E/"test_pairs.json"); pairs = pairs.get("pairs", pairs) if isinstance(pairs, dict) else pairs
with open("submission.jsonl", "w", encoding="utf-8") as f:
    for p in pairs:
        m = load(E/"merchants"/f"{p['merchant_id']}.json"); t = load(E/"triggers"/f"{p['trigger_id']}.json")
        c = load(E/"customers"/f"{p['customer_id']}.json") if p.get("customer_id") else None
        f.write(json.dumps({"test_id": p["test_id"], **compose(load(E/"categories"/f"{m['category_slug']}.json"), m, t, c)}, ensure_ascii=False) + "\n")
