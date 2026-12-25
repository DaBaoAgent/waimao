"""把 round1 队列 + 预检结果 + 重抓/枚举候选，合成可发送的第二轮队列。

规则：
  ok            → 发（已验证 250）
  catch_all     → 发但标风险（网关 accept-then-bounce，只能靠小量试水）
  user_unknown  → 不发，换候选；无候选则转表单/电话
  unreachable / deferred → 暂挂，下轮重试
  no_mx / dead  → 不发（公司邮箱域不存在）
输出：data\clean\send_queue_round2.csv
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


FREE_MAIL = {"hotmail.co.uk", "hotmail.com", "msn.com", "outlook.com", "gmail.com",
             "yahoo.com", "btinternet.com", "tiscali.co.uk", "fsmail.net", "aol.com"}

# 人工从官网/搜索结果确认的替换地址（domain -> email）
OVERRIDES = {
    "remtec-uk.com": "sales@remtec-uk.com",
    "oakhammobility.co.uk": "sales@aspire2.co.uk",
}


def main() -> None:
    rows = list(csv.DictReader(open(CLEAN / "send_queue_round1.csv", encoding="utf-8-sig")))
    ver = load_json(CLEAN / "email_verify.json", {})
    pat = {r["domain"]: r for r in load_json(CLEAN / "pattern_candidates.json", [])}
    fixed = {r["group_id"]: r for r in
             csv.DictReader(open(CLEAN / "contacts_fixed.csv", encoding="utf-8-sig"))} \
        if (CLEAN / "contacts_fixed.csv").exists() else {}
    bounces = load_json(CLEAN / "bounces.json", {"items": []})["items"]
    bounced = {i["rcpt"].lower() for i in bounces if i.get("rcpt")}
    st = load_json(CLEAN / "send_state.json", {"sent": {}})
    sent = st.get("sent", {})

    out = []
    for r in rows:
        cur = (r.get("email") or "").lower()
        st_cur = ver.get(cur, {}).get("status", "no_email" if not cur else "unverified")
        dom = cur.split("@")[1] if "@" in cur else ""
        was_bounce = cur in bounced
        gid = r["group_id"]

        cands: list[tuple[str, str]] = []
        if cur:
            cands.append((cur, "原地址"))
        if dom and dom in OVERRIDES:
            cands.append((OVERRIDES[dom], "官网搜索"))
        for h in pat.get(dom, {}).get("hits", []):
            cands.append((h["email"], "域名枚举"))
        fx = fixed.get(gid)
        if fx:
            for c in (fx.get("candidates") or "").split(";"):
                if c:
                    cands.append((c, "官网重抓"))
        # 免费邮箱域的枚举结果不是对方公司的地址，剔除
        cands = [(e, s) for e, s in cands
                 if "@" in e and (e.split("@")[1] not in FREE_MAIL or e == cur)]

        def status_of(e: str) -> str:
            if any(h["email"] == e for h in pat.get(dom, {}).get("hits", [])):
                return "ok"  # pattern_probe 已做过 250 校验，但未落缓存
            return ver.get(e, {}).get("status", "unverified")

        best = None
        # 1) 已发过且没退信的，保持原地址
        if gid in sent and not was_bounce and st_cur in ("ok", "catch_all"):
            best = (cur, "原地址")
        # 2) 优先已验证 ok 的候选（枚举/官网优先于原地址）
        if not best:
            for e, src in cands:
                if status_of(e) == "ok":
                    best = (e, src)
                    break
        # 3) 退而求其次：catch_all 的新候选（换过地址的允许试水）
        if not best:
            for e, src in cands:
                if status_of(e) == "catch_all" and e != cur and was_bounce:
                    best = (e, src + "(网关不可验证)")
                    break
        if not best and st_cur == "catch_all" and not was_bounce:
            best = (cur, "原地址(网关不可验证)")

        status = status_of(best[0]) if best else st_cur
        if best:
            action = "send" if status == "ok" else "send_risky"
        elif cur and st_cur in ("unreachable", "deferred", "unverified", "retry"):
            action = "hold"
            best = (cur, "待复检")
        else:
            action = "manual"

        out.append({
            **{k: r.get(k, "") for k in ("group_id", "group_name", "country", "branches", "cities",
                                          "icp_score", "tier", "brands", "website", "phone")},
            "email": best[0] if best else "",
            "email_status": status,
            "email_source": best[1] if best else "",
            "prev_email": cur,
            "bounced_before": int(was_bounce),
            "action": action,
            "note": ("换地址：" + best[1]) if best and best[0] != cur else ("退信，待换渠道" if was_bounce else ""),
        })

    cols = list(out[0].keys())
    with open(CLEAN / "send_queue_round2.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(out)

    from collections import Counter
    print("总组:", len(out), dict(Counter(o["action"] for o in out)))
    print("换地址:", sum(1 for o in out if o["email"] and o["email"] != o["prev_email"]))
    print("退信组里救回:", sum(1 for o in out if o["bounced_before"] and o["action"].startswith("send")))
    print("退信组里仍无法投递:", sum(1 for o in out if o["bounced_before"] and not o["action"].startswith("send")))
    print("-> data\\clean\\send_queue_round2.csv")


if __name__ == "__main__":
    main()
