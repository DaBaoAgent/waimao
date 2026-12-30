"""每周名单补充编排（计划任务 Waimao_RefillWeekly 周一 09:00 调用）。

步骤：
  1) collect_round3.py   从厂商公开经销商查询页抓新经销商 → 预检 → 有新公司就新建一轮队列
  2) requeue_holds       把各轮队列里 action=hold（上轮 deferred/unreachable 未判死）的地址重探一次，
                         ok → send，catch_all → send_risky，仍不通的保持 hold
  3) 写 data/clean/refill_summary.json，并把汇总追加到 logs\\refill.log
发送端 send_mail.py 每次运行会自动合并所有 send_queue_round*.csv，无需改任何配置。
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
LOG = ROOT / "logs" / "refill.log"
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


def requeue_holds() -> dict:
    from concurrent.futures import ThreadPoolExecutor

    sys.path.insert(0, str(ROOT / "workers"))
    from email_verify import probe

    stats = {"checked": 0, "to_send": 0, "to_risky": 0, "still_hold": 0, "changes": []}
    for p in sorted(CLEAN.glob("send_queue_round*.csv")):
        rows = list(csv.DictReader(open(p, encoding="utf-8-sig")))
        cols = list(rows[0].keys())
        todo = [r for r in rows if r.get("action") == "hold" and r.get("email")]
        if not todo:
            continue
        stats["checked"] += len(todo)

        def one(r: dict) -> str:
            try:
                return probe(r["email"]).get("status", "unreachable")
            except Exception:
                return "unreachable"

        with ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(one, todo))
        changed = False
        for r, st in zip(todo, results):
            new_action = {"ok": "send", "catch_all": "send_risky"}.get(st)
            if new_action:
                r["action"] = new_action
                r["email_status"] = st
                r["note"] = (r.get("note", "") + f"；{datetime.now():%m-%d} 复检转 {st}").strip("；")
                stats["to_send" if new_action == "send" else "to_risky"] += 1
                stats["changes"].append({"file": p.name, "group_id": r["group_id"],
                                         "email": r["email"], "new_action": new_action})
                changed = True
            else:
                r["email_status"] = st
                stats["still_hold"] += 1
        if changed:
            with open(p, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=cols)
                w.writeheader()
                w.writerows(rows)
    return stats


def queue_summary() -> dict:
    import re
    st = json.loads((CLEAN / "send_state.json").read_text(encoding="utf-8"))
    sent = set(st.get("sent", {}))
    followed = set(st.get("followups", {}))
    merged: dict[str, dict] = {}
    for p in sorted(CLEAN.glob("send_queue_round*.csv"),
                    key=lambda x: int(re.search(r"round(\d+)", x.name).group(1))):
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            merged[r["group_id"]] = r
    avail = Counter(r.get("action", "?") for gid, r in merged.items() if gid not in sent)
    return {"new_send_ready": avail.get("send", 0), "new_risky_ready": avail.get("send_risky", 0),
            "hold": avail.get("hold", 0), "manual": avail.get("manual", 0),
            "followup_done": len(followed), "followup_pending_est": len(sent) - len(followed)}


def main() -> None:
    out = {"started": datetime.now().isoformat(timespec="seconds")}
    print("== 1) 抓新经销商 ==")
    for script in ("collect_round4.py", "collect_round3.py"):
        txt = run(script)
        print(txt[-1500:])
        try:
            # 采集脚本把日志写在最后一段 JSON
            j = txt[txt.rindex("{"):]
            out[script.replace(".py", "")] = json.loads(j)
        except Exception:
            out[script.replace(".py", "")] = {"raw_tail": txt[-300:]}

    print("== 2) 复检 hold 地址 ==")
    out["requeue"] = requeue_holds()
    print(json.dumps({k: v for k, v in out["requeue"].items() if k != "changes"}, ensure_ascii=False))

    out["queues"] = queue_summary()
    out["finished"] = datetime.now().isoformat(timespec="seconds")
    (CLEAN / "refill_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("== 汇总 ==")
    print(json.dumps(out["queues"], ensure_ascii=False, indent=1))
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({k: v for k, v in out.items() if k != "requeue"}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()