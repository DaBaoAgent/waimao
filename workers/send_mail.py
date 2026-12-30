"""按队列发送（unqcare 企业邮箱 SMTP），带每日上限、随机间隔与状态续跑。

四段编排（同一个每日总额度 daily_cap=30 内，优先级 primary > followup > followup2 > risky）：
  1) primary  ：新名单首封（各轮 send_queue_round*.csv 里 action=send 且已验证 ok），
                按 group_id 稳定分组 A/B 两版主题与开头（见 outreach_text.render）
  2) followup ：首封发出 ≥followup_after_days 天、未退信未回复的组，发第二封跟进（render_followup）
                每日上限 limits.followup_daily_cap，每组只跟进一次
  3) followup2：followup 发出 ≥followup2_after_days 天、未退信未回复的组，发第三封（render_followup2，只邀约不报价）
                每日上限 limits.followup2_daily_cap，每组只发一次
  4) risky    ：catch-all 网关地址小批试水（action=send_risky），每日上限 limits.risky_daily_cap

用法：
  python workers\send_mail.py --dry-run            # 只看今天计划，不发
  python workers\send_mail.py --dry-run --limit 3  # 只看前 3 封全文
  python workers\send_mail.py                      # 发今日批次（计划任务 17:30 调用）
  python workers\send_mail.py --test-to a@b.com    # 发一封首封模板测试信
状态：data\clean\send_state.json（重跑不会重复发；opt_out 由 reply_scan 自动写入，也可手工标）
"""

import argparse
import csv
import hashlib
import json
import random
import re
import smtplib
import ssl
import time
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from outreach_text import render, render_followup, render_followup2

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
STATE = CLEAN / "send_state.json"


def pick_variant(group_id: str, variants: list[str] | None = None) -> str:
    """首封 A/B 分组：按 group_id 稳定分配，重跑不会换组。variants 只留一个即收敛到该版。"""
    vs = [v for v in (variants or ["A", "B"]) if v in ("A", "B")] or ["A", "B"]
    if len(vs) == 1:
        return vs[0]
    return vs[int(hashlib.md5(group_id.encode()).hexdigest(), 16) % len(vs)]


def cfg() -> dict:
    return json.load(open(ROOT / "config" / "outreach.json", encoding="utf-8"))


def auth_code(c: dict) -> str:
    text = Path(c["smtp"]["pass_file"]).read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"(?:授权码|密码|password)\s*[：:]\s*(\S+)", text, re.I)
    if not m:
        raise SystemExit("凭据文件里没找到授权码/密码")
    return m.group(1)


def load_state() -> dict:
    if STATE.exists():
        return json.load(open(STATE, encoding="utf-8"))
    return {"sent": {}, "failed": {}, "days": {}}


def save_state(st: dict) -> None:
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def today_cap(c: dict, st: dict) -> int:
    lim = c["limits"]
    used = st["days"].get(str(date.today()), 0)
    cap = lim["warmup_cap"] if len(st["days"]) < lim["warmup_days"] else lim["daily_cap"]
    return max(0, cap - used)


def load_queues() -> dict[str, dict]:
    """合并所有轮次队列（round2、round3…），同一 group_id 以轮次高的为准。"""
    rows: dict[str, dict] = {}
    for p in sorted(CLEAN.glob("send_queue_round*.csv"),
                    key=lambda x: int(re.search(r"round(\d+)", x.name).group(1))):
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            r["_round"] = p.stem
            rows[r["group_id"]] = r
    return rows


def bounced_sets() -> tuple[set[str], set[str]]:
    """(退信 group_id 集合, 退信收件地址集合)"""
    gids, rcpts = set(), set()
    p = CLEAN / "bounce_report.csv"
    if p.exists():
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            if r.get("group_id"):
                gids.add(r["group_id"])
            if r.get("email"):
                rcpts.add(r["email"].lower())
    b = CLEAN / "bounces.json"
    if b.exists():
        try:
            for i in json.load(open(b, encoding="utf-8")).get("items", []):
                if i.get("group_id"):
                    gids.add(i["group_id"])
                if i.get("rcpt"):
                    rcpts.add(i["rcpt"].lower())
        except Exception:
            pass
    return gids, rcpts


def build_plan(c: dict, st: dict, limit_cap: int) -> tuple[list[dict], dict]:
    """返回 (按顺序排好的计划, 统计)。计划元素：group_id,email,kind,subject,body"""
    lim = c["limits"]
    rows = load_queues()
    sent = st["sent"]
    followed = st.get("followups", {})
    followed2 = st.get("followups2", {})
    bgids, brcpts = bounced_sets()
    opt_out = set(st.get("opt_out", {}))
    today = str(date.today())
    used_bucket = st.get("buckets", {}).get(today, {})
    variants = lim.get("ab_variants") or ["A", "B"]

    budget = limit_cap
    info = {"budget": budget}

    # ---- 1) primary ----
    prim = [r for r in rows.values()
            if r.get("action") == "send" and r.get("email")
            and r["group_id"] not in sent and r["group_id"] not in bgids
            and r["group_id"] not in opt_out]
    prim.sort(key=lambda r: (r.get("country") != "GB", -int(r.get("icp_score") or 0), r["group_id"]))

    # ---- 2) followup ----
    after_days = int(lim.get("followup_after_days", 7))
    fu_cap_left = max(0, int(lim.get("followup_daily_cap", 0)) - used_bucket.get("followup", 0))
    fu_cands = []
    for gid, s in sent.items():
        if gid in followed or gid in bgids or gid in opt_out:
            continue
        if (s.get("email", "")).lower() in brcpts:
            continue
        try:
            age = (datetime.now() - datetime.fromisoformat(s["at"])).days
        except Exception:
            continue
        if age < after_days:
            continue
        row = rows.get(gid)
        if not row:
            continue
        fu_cands.append((s["at"], gid, row))
    fu_cands.sort()

    # ---- 3) followup2 ----（followup 1 之后 ≥followup2_after_days 天的第三封，只邀约不报价）
    after2_days = int(lim.get("followup2_after_days", 7))
    fu2_cap_left = max(0, int(lim.get("followup2_daily_cap", 0)) - used_bucket.get("followup2", 0))
    fu2_cands = []
    for gid, s in followed.items():
        if gid in followed2 or gid in bgids or gid in opt_out:
            continue
        if (s.get("email", "")).lower() in brcpts:
            continue
        try:
            age = (datetime.now() - datetime.fromisoformat(s["at"])).days
        except Exception:
            continue
        if age < after2_days:
            continue
        row = rows.get(gid)
        if not row:
            continue
        fu2_cands.append((s["at"], gid, row))
    fu2_cands.sort()

    # ---- 4) risky ----
    risky_cap_left = max(0, int(lim.get("risky_daily_cap", 0)) - used_bucket.get("risky", 0))
    risky = [r for r in rows.values()
             if r.get("action") == "send_risky" and r.get("email")
             and r["group_id"] not in sent and r["group_id"] not in bgids
             and r["group_id"] not in opt_out]
    risky.sort(key=lambda r: (r.get("country") != "GB", -int(r.get("icp_score") or 0), r["group_id"]))

    info.update({"primary_avail": len(prim), "followup_avail": len(fu_cands),
                 "followup2_avail": len(fu2_cands), "risky_avail": len(risky),
                 "followup_cap_left": fu_cap_left, "followup2_cap_left": fu2_cap_left,
                 "risky_cap_left": risky_cap_left})

    plan: list[dict] = []
    remain = budget

    def take_primary(n: int):
        for r in prim[:n]:
            v = pick_variant(r["group_id"], variants)
            subj, body = render(r, c, v)
            plan.append({"group_id": r["group_id"], "email": r["email"], "kind": "primary",
                         "subject": subj, "body": body, "variant": v, "_row": r})

    def take_followup(n: int):
        for at, gid, r in fu_cands[:n]:
            subj, body = render_followup(r, c, sent[gid].get("variant", "A"))
            plan.append({"group_id": gid, "email": sent[gid]["email"], "kind": "followup",
                         "subject": subj, "body": body, "_row": r})

    def take_followup2(n: int):
        for at, gid, r in fu2_cands[:n]:
            subj, body = render_followup2(r, c, sent[gid].get("variant", "A"))
            plan.append({"group_id": gid, "email": followed[gid]["email"], "kind": "followup2",
                         "subject": subj, "body": body, "_row": r})

    def take_risky(n: int):
        for r in risky[:n]:
            v = pick_variant(r["group_id"], variants)
            subj, body = render(r, c, v)
            plan.append({"group_id": r["group_id"], "email": r["email"], "kind": "risky",
                         "subject": subj, "body": body, "variant": v, "_row": r})

    n = min(remain, len(prim))
    take_primary(n); remain -= n
    n = min(remain, fu_cap_left, len(fu_cands))
    take_followup(n); remain -= n
    n = min(remain, fu2_cap_left, len(fu2_cands))
    take_followup2(n); remain -= n
    n = min(remain, risky_cap_left, len(risky))
    take_risky(n); remain -= n

    info["planned"] = {"primary": sum(1 for p in plan if p["kind"] == "primary"),
                       "followup": sum(1 for p in plan if p["kind"] == "followup"),
                       "followup2": sum(1 for p in plan if p["kind"] == "followup2"),
                       "risky": sum(1 for p in plan if p["kind"] == "risky")}
    return plan, info


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--test-to", default="")
    ap.add_argument("--test-followup", action="store_true", help="配合 --test-to：发一封跟进模板测试信")
    ap.add_argument("--country", default="")
    ap.add_argument("--force", action="store_true", help="周末也发")
    args = ap.parse_args()

    c = cfg()
    st = load_state()
    if (CLEAN / "SEND_PAUSE").exists() and not args.test_to:
        print("检测到 SEND_PAUSE 文件，今日不发。删除该文件即恢复。")
        return
    # 周末不发：B2B 冷邮件落在周六周日会被周一的新邮件埋掉
    if not args.test_to and not args.force and date.today().weekday() >= 5:
        print(f"今天是周{'六日'[date.today().weekday() - 5]}，B2B 邮件跳过。需要发就加 --force。")
        return
    cap = today_cap(c, st)

    if args.test_to:
        q = {"group_name": "Sample Dealer", "country": "GB", "cities": "Leeds",
             "branches": "1", "brands": "invacare", "icp_score": 90}
        if args.test_followup:
            subject, body = render_followup(q, c)
            subject = "[TEST-FU] " + subject
        else:
            subject, body = render(q, c)
            subject = "[TEST] " + subject
        plan = [{"group_id": "TEST", "email": args.test_to, "kind": "primary",
                 "subject": subject, "body": body}]
        info = {"budget": 1}
    else:
        budget = min(args.limit or cap, cap)
        plan, info = build_plan(c, st, budget)
        if args.country:
            plan = [p for p in plan if p["_row"].get("country") == args.country]

    print(f"today_cap={cap} {json.dumps(info, ensure_ascii=False)}")
    if args.dry_run:
        for p in plan:
            print("\n" + "=" * 70 +
                  f"\n[{p['kind']}] {p['group_id']} -> {p['email']}\nSubject: {p['subject']}\n\n{p['body']}")
        return
    if not plan:
        print("今天额度已用完，或队列/跟进都已发完")
        return

    ctx = ssl.create_default_context()
    s = smtplib.SMTP_SSL(c["smtp"]["host"], c["smtp"]["port"], context=ctx, timeout=30)
    s.login(c["smtp"]["user"], auth_code(c))

    ok = 0
    today = str(date.today())
    st.setdefault("buckets", {})
    st["buckets"].setdefault(today, {"primary": 0, "followup": 0, "followup2": 0, "risky": 0})
    st.setdefault("followups", {})
    st.setdefault("followups2", {})
    for i, p in enumerate(plan, 1):
        msg = EmailMessage()
        msg["Subject"] = p["subject"]
        msg["From"] = formataddr((f"{c['sender']['name_en']} | {c['sender']['company_en']}",
                                  c["smtp"]["user"]))
        msg["To"] = p["email"]
        msg["Reply-To"] = c["smtp"]["user"]
        msg["Date"] = formatdate(localtime=True)
        mid = make_msgid(domain=c["smtp"]["user"].split("@")[-1])
        msg["Message-ID"] = mid
        msg.set_content(p["body"])
        kind = p["kind"]
        try:
            s.send_message(msg)
            ok += 1
            now = datetime.now().isoformat(timespec="seconds")
            if not args.test_to:
                if kind == "followup":
                    st["followups"][p["group_id"]] = {"email": p["email"], "at": now, "mid": mid}
                elif kind == "followup2":
                    st["followups2"][p["group_id"]] = {"email": p["email"], "at": now, "mid": mid}
                else:
                    st["sent"][p["group_id"]] = {"email": p["email"], "at": now, "mid": mid,
                                                 "kind": kind, "variant": p.get("variant", "A")}
                st["days"][today] = st["days"].get(today, 0) + 1
                st["buckets"][today][kind] = st["buckets"][today].get(kind, 0) + 1
            print(f"[{i}/{len(plan)}] sent [{kind}] {p['group_id']} -> {p['email']}")
        except Exception as e:  # noqa: BLE001
            if not args.test_to:
                st["failed"][f"{p['group_id']}:{kind}"] = {"email": p["email"], "err": str(e)[:120],
                                                           "at": datetime.now().isoformat(timespec="seconds")}
            print(f"[{i}/{len(plan)}] FAIL [{kind}] {p['group_id']} {p['email']}: {e}")
        if not args.test_to:
            save_state(st)
        if i < len(plan):
            time.sleep(random.randint(c["limits"]["gap_sec_min"], c["limits"]["gap_sec_max"]))
    s.quit()
    print(json.dumps({"sent_now": ok, "failed": len(plan) - ok,
                      "today_total": st["days"].get(today, 0),
                      "today_buckets": st["buckets"][today]}))


if __name__ == "__main__":
    main()