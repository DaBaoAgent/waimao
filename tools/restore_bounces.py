"""从 bounce_report.csv 还原历史退信记录到 bounces.json（避免被新邮箱的空收件箱覆盖）。"""
import csv, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"

rows = list(csv.DictReader(open(CLEAN / "bounce_report.csv", encoding="utf-8-sig")))
items = []
for r in rows:
    items.append({
        "date": r.get("sent_at", ""),
        "from": "PostMaster <postmaster@qq.com>",
        "subject": "来自qq.com的退信",
        "rcpt": r.get("email", ""),
        "orig_subject": "",
        "diag": "",
        "reason": r.get("reason", ""),
        "snippet": r.get("detail", ""),
        "group_id": r.get("group_id", ""),
    })
p = CLEAN / "bounces.json"
cur = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"items": []}
have = {i.get("rcpt", "").lower() for i in cur.get("items", [])}
for it in items:
    if it["rcpt"].lower() not in have:
        cur.setdefault("items", []).append(it)
cur["count"] = len(cur["items"])
p.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
print("bounces.json 现有", cur["count"], "条")
