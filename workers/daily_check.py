"""每日巡检：拉退信 + 统计可发余量（新名单/跟进/catch-all 试水），写成 daily_status.json。

计划任务 Waimao_BounceCheck 每天 18:10 调用（静默）。
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
PY = sys.executable

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def run(script: str, *args: str) -> str:
    p = subprocess.run([PY, str(ROOT / "workers" / script), *args],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore")
    return (p.stdout or "") + (("\n[stderr] " + p.stderr) if p.stderr else "")


def merged_queue() -> dict[str, dict]:
    rows: dict[str, dict] = {}
    import re
    files = sorted(CLEAN.glob("send_queue_round*.csv"),
                   key=lambda x: int(re.search(r"round(\d+)", x.name).group(1)))
    for p in files:
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            rows[r["group_id"]] = r
    return rows


def main() -> None:
    print("== 拉取退信 ==")
    print(run("read_bounces.py", "--days", "3"))

    print("== 扫描回复/退订 ==")
    print(run("reply_scan.py", "--days", "3"))

    st = json.loads((CLEAN / "send_state.json").read_text(encoding="utf-8"))
    sent = st.get("sent", {})
    sent_ids = set(sent)
    followed = st.get("followups", {})
    followed2 = st.get("followups2", {})
    opt_out = st.get("opt_out", {})
    q = merged_queue()
    pending = [r for r in q.values() if r["group_id"] not in sent_ids]
    by_action: dict[str, int] = {}
    for r in pending:
        by_action[r.get("action", "?")] = by_action.get(r.get("action", "?"), 0) + 1

    b = json.loads((CLEAN / "bounces.json").read_text(encoding="utf-8"))
    items = b.get("items", [])
    bounce_rcpt = {i.get("rcpt", "").lower() for i in items if i.get("rcpt")}
    bounce_gid = {i.get("group_id") for i in items if i.get("group_id")}
    br = CLEAN / "bounce_report.csv"
    if br.exists():
        for r in csv.DictReader(open(br, encoding="utf-8-sig")):
            if r.get("group_id"):
                bounce_gid.add(r["group_id"])
            if r.get("email"):
                bounce_rcpt.add(r["email"].lower())

    # 待跟进：已发、≥7 天、没退信、没跟进过
    after_days = 7
    fu_pending = 0
    for gid, s in sent.items():
        if gid in followed or gid in bounce_gid or s.get("email", "").lower() in bounce_rcpt:
            continue
        try:
            if (datetime.now() - datetime.fromisoformat(s["at"])).days >= after_days:
                fu_pending += 1
        except Exception:
            pass

    # 待发 followup 2：已发过 followup 1、满 followup2_after_days 天、没退信、没退订
    after2_days = 7
    fu2_pending = 0
    for gid, s in followed.items():
        if gid in followed2 or gid in opt_out or gid in bounce_gid or s.get("email", "").lower() in bounce_rcpt:
            continue
        try:
            if (datetime.now() - datetime.fromisoformat(s["at"])).days >= after2_days:
                fu2_pending += 1
        except Exception:
            pass

    rep = {"items": []}
    rp = CLEAN / "replies.json"
    if rp.exists():
        try:
            rep = json.loads(rp.read_text(encoding="utf-8"))
        except Exception:
            pass
    r_items = [i for i in rep.get("items", []) if i.get("class") != "auto_reply"]
    status = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "sent_total": len(sent_ids),
        "bounce_total": len(items),
        "bounce_rate": round(len(items) / max(1, len(sent_ids)), 3),
        "pending_total": len(pending),
        "pending_by_action": by_action,
        "followup_sent_total": len(followed),
        "followup_pending": fu_pending,
        "followup2_sent_total": len(followed2),
        "followup2_pending": fu2_pending,
        "opt_out_total": len(opt_out),
        "replies_total": len(r_items),
        "replies_needs_human": sum(1 for i in r_items if i.get("needs_human")),
        "failed_total": len(st.get("failed", {})),
        "last_send_at": max((s.get("at", "") for s in sent.values()), default=""),
    }
    (CLEAN / "daily_status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")

    print("== 今日状态 ==")
    print(json.dumps(status, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()