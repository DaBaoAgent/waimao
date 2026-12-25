"""把发送队列渲染成一封封 .txt（不发送），用于预览与留档。

用法：python workers\render_outbox.py [--limit 5]
产出：outbox\{group_id}.txt、outbox\manifest.csv
"""

import csv
import json
import sys
from pathlib import Path

from outreach_text import render

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
OUT = ROOT / "outbox"


def main() -> None:
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
    cfg = json.load(open(ROOT / "config" / "outreach.json", encoding="utf-8"))
    rows = [r for r in csv.DictReader(open(CLEAN / "send_queue_round1.csv", encoding="utf-8-sig"))
            if r["action"] == "send"]
    if limit:
        rows = rows[:limit]
    OUT.mkdir(exist_ok=True)
    manifest = []
    for q in rows:
        subject, body = render(q, cfg)
        (OUT / f"{q['group_id']}.txt").write_text(
            f"To: {q['email']}\nSubject: {subject}\n\n{body}", encoding="utf-8")
        manifest.append({"group_id": q["group_id"], "country": q["country"],
                         "company": q["group_name"], "email": q["email"],
                         "subject": subject, "words": len(body.split())})
    with open(OUT / "manifest.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(manifest[0].keys()))
        w.writeheader()
        w.writerows(manifest)
    print(json.dumps({"rendered": len(manifest), "max_words": max(m["words"] for m in manifest)},
                     ensure_ascii=False))
    print((OUT / f"{manifest[0]['group_id']}.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
