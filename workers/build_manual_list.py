"""导出 hold + manual 的人工跟进清单 data/clean/manual_call_list.csv。

来源：data/clean/send_queue_round*.csv 中 action 为 hold / manual 且未在 send_state.json 发过的组。
排序：按国家分组（GB 在前），组内电话可清的（有号码）在前，其次 icp_score 降序。

用法：python workers/build_manual_list.py
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
OUT = CLEAN / "manual_call_list.csv"


def main() -> None:
    st = json.loads((CLEAN / "send_state.json").read_text(encoding="utf-8"))
    sent = set(st.get("sent", {}))

    merged: dict[str, dict] = {}
    for p in sorted(CLEAN.glob("send_queue_round*.csv")):
        if p.name not in ("send_queue_round2.csv", "send_queue_round3.csv"):
            continue
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            r["_round"] = p.stem.replace("send_queue_", "")
            merged[r["group_id"]] = r

    rows = [r for r in merged.values()
            if r.get("action") in ("hold", "manual") and r["group_id"] not in sent]

    def phone_ok(r: dict) -> int:
        return 1 if re.search(r"\d", r.get("phone", "")) else 0

    rows.sort(key=lambda r: (r.get("country") != "GB", r.get("country", ""),
                             -phone_ok(r), -int(float(r.get("icp_score") or 0))))

    cols = ["group_id", "company", "country", "city", "website", "phone", "email",
            "action", "email_status", "tier", "round", "note"]
    with open(OUT, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({
                "group_id": r["group_id"], "company": r["group_name"], "country": r["country"],
                "city": r.get("cities", ""), "website": r.get("website", ""),
                "phone": r.get("phone", ""), "email": r.get("email", ""),
                "action": r["action"], "email_status": r.get("email_status", ""),
                "tier": r.get("tier", ""), "round": r["_round"], "note": r.get("note", ""),
            })
    print("写出", OUT, len(rows), "条")
    print("  按国家:", dict(Counter(r["country"] for r in rows)))
    print("  按 action:", dict(Counter(r["action"] for r in rows)))
    print("  有电话:", sum(phone_ok(r) for r in rows),
          "| 有官网:", sum(1 for r in rows if r.get("website")),
          "| 有邮箱:", sum(1 for r in rows if r.get("email")))


if __name__ == "__main__":
    main()
