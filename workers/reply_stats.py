"""按首封 A/B 版本统计：发送数 / 退信数 / 回复数 / 退订数 / 回复率。

用法：python workers\reply_stats.py [--json-only]
数据来源：send_state.json（sent.variant）、bounces.json + bounce_report.csv、replies.json
产出：data\clean\reply_stats.json + 控制台表格
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"


def load(p: Path, default: dict) -> dict:
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return default


def bounce_ids() -> tuple[set[str], set[str]]:
    gids, rcpts = set(), set()
    b = load(CLEAN / "bounces.json", {"items": []})
    for i in b.get("items", []):
        if i.get("group_id"):
            gids.add(i["group_id"])
        if i.get("rcpt"):
            rcpts.add(i["rcpt"].lower())
    p = CLEAN / "bounce_report.csv"
    if p.exists():
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            if r.get("group_id"):
                gids.add(r["group_id"])
            if r.get("email"):
                rcpts.add(r["email"].lower())
    return gids, rcpts


def collect() -> dict:
    st = load(CLEAN / "send_state.json", {"sent": {}, "followups": {}})
    sent = st.get("sent", {})
    rep = load(CLEAN / "replies.json", {"items": []})
    bgids, brcpts = bounce_ids()

    gid_variant = {gid: (s.get("variant") or "A") for gid, s in sent.items()}
    email_variant = {}
    for gid, v in gid_variant.items():
        email_variant[(sent[gid].get("email") or "").lower()] = v

    out = defaultdict(lambda: {"sent": 0, "bounced": 0, "replied": 0, "opt_out": 0})
    for gid, s in sent.items():
        v = gid_variant[gid]
        out[v]["sent"] += 1
        if gid in bgids or (s.get("email") or "").lower() in brcpts:
            out[v]["bounced"] += 1

    seen_pairs = set()
    for it in rep.get("items", []):
        gid = it.get("group_id")
        key = (gid, it.get("mid"))
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        v = gid_variant.get(gid) or email_variant.get((it.get("email") or "").lower())
        if not v:
            continue
        if it.get("class") == "auto_reply":
            continue
        out[v]["replied"] += 1
        if it.get("class") == "opt_out":
            out[v]["opt_out"] += 1

    rows = {}
    for v in sorted(out):
        d = dict(out[v])
        d["reply_rate"] = round(d["replied"] / d["sent"], 4) if d["sent"] else 0.0
        d["bounce_rate"] = round(d["bounced"] / d["sent"], 4) if d["sent"] else 0.0
        d["opt_out_rate"] = round(d["opt_out"] / d["sent"], 4) if d["sent"] else 0.0
        rows[v] = d
    return {"variants": rows, "sent_total": len(sent),
            "followup1_total": len(st.get("followups", {})),
            "followup2_total": len(st.get("followups2", {})),
            "opt_out_total": len(st.get("opt_out", {}))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-only", action="store_true")
    args = ap.parse_args()
    res = collect()
    (CLEAN / "reply_stats.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if not args.json_only:
        print(f"{'variant':<8}{'sent':>6}{'bounced':>9}{'replied':>9}{'opt_out':>9}{'reply_rate':>12}{'bounce_rate':>13}")
        for v, d in res["variants"].items():
            print(f"{v:<8}{d['sent']:>6}{d['bounced']:>9}{d['replied']:>9}{d['opt_out']:>9}"
                  f"{d['reply_rate']*100:>11.1f}%{d['bounce_rate']*100:>12.1f}%")
        print(json.dumps({k: res[k] for k in res if k != "variants"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
