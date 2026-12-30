"""每周指标周报：从运行状态汇总 国家 / 来源(轮次) / 主题变体 的发送、退信、回复、退订、待跟进。

只读 data\\clean 下的状态文件，不写 send_state.json，不触发任何发送动作。
产出 Markdown 到 data\\clean\\weekly_report.md（可用 --out 指定）。

用法：
  python workers\\weekly_metrics.py                 # 最近 7 天 → data\\clean\\weekly_report.md
  python workers\\weekly_metrics.py --days 30       # 最近 30 天
  python workers\\weekly_metrics.py --days 7 --out logs\\weekly_report.md
  python workers\\weekly_metrics.py --now 2026-12-29T18:10:00   # 回放：以指定时刻为窗口右端
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
DEFAULT_OUT = CLEAN / "weekly_report.md"

VARIANT_KEYS = ("variant", "subject_variant", "subject_id", "ab", "template_id")


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def parse_dt(value) -> datetime | None:
    if not value:
        return None
    s = str(value).strip().replace("Z", "").replace("/", "-")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19] if "T" in s or " " in s else s[:10], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s[:26])
    except Exception:
        return None


def load_queues(clean: Path):
    """合并所有轮次队列。返回 (以高轮次为准的行, 每个组最早出现的轮次)。"""
    rows: dict[str, dict] = {}
    origin: dict[str, str] = {}
    files = sorted(clean.glob("send_queue_round*.csv"),
                   key=lambda p: int(re.search(r"round(\d+)", p.name).group(1)))
    for p in files:
        rnd = "round" + re.search(r"round(\d+)", p.name).group(1)
        with open(p, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                gid = (r.get("group_id") or "").strip()
                if not gid:
                    continue
                if gid not in origin:
                    origin[gid] = rnd
                rows[gid] = r
    return rows, origin


def load_bounces(clean: Path):
    """退信集合：group_id 与收件地址（与 send_mail.bounced_sets 同口径）。"""
    gids: set[str] = set()
    emails: set[str] = set()
    p = clean / "bounce_report.csv"
    if p.exists():
        with open(p, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("group_id"):
                    gids.add(r["group_id"].strip())
                if r.get("email"):
                    emails.add(r["email"].strip().lower())
    b = load_json(clean / "bounces.json", {})
    for item in (b.get("items", []) if isinstance(b, dict) else []):
        if item.get("group_id"):
            gids.add(str(item["group_id"]).strip())
        if item.get("rcpt"):
            emails.add(str(item["rcpt"]).strip().lower())
    return gids, emails


def load_replies(clean: Path, st: dict):
    """回复集合：send_state.replies（若有）/ data/clean/replies.json（若有）/ opt_out 里标注 replied 的记录。"""
    gids: set[str] = set()
    emails: set[str] = set()

    def add_record(rec):
        if isinstance(rec, dict):
            if rec.get("group_id"):
                gids.add(str(rec["group_id"]).strip())
            if rec.get("email"):
                emails.add(str(rec["email"]).strip().lower())

    for key in ("replies", "reply"):
        val = st.get(key)
        if isinstance(val, dict):
            for gid, rec in val.items():
                gids.add(str(gid).strip())
                add_record(rec)
        elif isinstance(val, list):
            for rec in val:
                add_record(rec)

    rp = load_json(clean / "replies.json", None)
    if isinstance(rp, dict):
        for rec in rp.get("items", []):
            add_record(rec)
    elif isinstance(rp, list):
        for rec in rp:
            add_record(rec)

    for gid, rec in (st.get("opt_out") or {}).items():
        reason = str(rec.get("reason", "")).lower() if isinstance(rec, dict) else ""
        if "reply" in reason or "replied" in reason:
            gids.add(str(gid).strip())
            add_record(rec)
    return gids, emails


def pct(num: int, den: int) -> str:
    return f"{num / den * 100:.1f}%" if den else "—"


def fmt_window(start: datetime, end: datetime) -> str:
    return f"{start:%Y-%m-%d %H:%M} → {end:%Y-%m-%d %H:%M}"


def build_report(clean: Path, days: int, now: datetime) -> tuple[str, dict]:
    start = now - timedelta(days=days)
    st = load_json(clean / "send_state.json", {}) or {}
    queues, origin = load_queues(clean)
    bounce_gids, bounce_emails = load_bounces(clean)
    reply_gids, reply_emails = load_replies(clean, st)
    opt_out = st.get("opt_out") or {}
    optout_gids = {str(g).strip() for g in opt_out}
    optout_emails = {str(v.get("email", "")).strip().lower() for v in opt_out.values() if isinstance(v, dict)}
    followed = st.get("followups") or {}

    country_fallback: dict[str, str] = {}
    br = clean / "bounce_report.csv"
    if br.exists():
        with open(br, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("group_id") and r.get("country"):
                    country_fallback[r["group_id"]] = r["country"]

    cohort: dict[str, dict] = {}
    total_sent_ever = 0
    for gid, rec in (st.get("sent") or {}).items():
        if not isinstance(rec, dict):
            continue
        email = str(rec.get("email", "")).strip().lower()
        if gid.upper() == "TEST" or "verifier.port25.com" in email:
            continue
        total_sent_ever += 1
        at = parse_dt(rec.get("at"))
        if at is None or not (start <= at <= now):
            continue
        q = queues.get(gid, {})
        country = (q.get("country") or country_fallback.get(gid) or "??").strip().upper()
        round_name = origin.get(gid, "未入队列")
        variant = ""
        for k in VARIANT_KEYS:
            if rec.get(k):
                variant = str(rec[k])
                break
        if not variant:
            for k in VARIANT_KEYS:
                if q.get(k):
                    variant = str(q[k])
                    break
        cohort[gid] = {
            "gid": gid,
            "email": email,
            "at": at,
            "country": country,
            "round": round_name,
            "variant": variant,
            "bounced": gid in bounce_gids or email in bounce_emails,
            "replied": gid in reply_gids or email in reply_emails,
            "opt_out": gid in optout_gids or email in optout_emails,
            "followed": gid in followed,
        }

    def stats(rows: list[dict]) -> dict:
        sent = len(rows)
        bo = sum(1 for r in rows if r["bounced"])
        rp = sum(1 for r in rows if r["replied"])
        oo = sum(1 for r in rows if r["opt_out"])
        pending = sum(1 for r in rows if not r["bounced"] and not r["opt_out"] and not r["followed"])
        return {"sent": sent, "bounced": bo, "rate": pct(bo, sent), "replies": rp,
                "opt_out": oo, "pending": pending}

    def table(key_name: str, key_fn, order=None) -> list[str]:
        buckets: dict[str, list[dict]] = {}
        for r in cohort.values():
            buckets.setdefault(key_fn(r), []).append(r)
        keys = sorted(buckets) if order is None else [k for k in order if k in buckets] + \
            sorted(k for k in buckets if k not in order)
        lines = [f"| {key_name} | 发送数 | 退信数 | 退信率 | 回复数 | 退订数 | 待跟进数 |",
                 "|---|---:|---:|---:|---:|---:|---:|"]
        for k in keys:
            s = stats(buckets[k])
            lines.append(f"| {k} | {s['sent']} | {s['bounced']} | {s['rate']} | {s['replies']} | "
                         f"{s['opt_out']} | {s['pending']} |")
        t = stats([r for k in keys for r in buckets[k]])
        lines.append(f"| **合计** | **{t['sent']}** | **{t['bounced']}** | **{t['rate']}** | "
                     f"**{t['replies']}** | **{t['opt_out']}** | **{t['pending']}** |")
        return lines

    all_stats = stats(list(cohort.values()))
    out: list[str] = []
    out.append(f"# waimao 周报 · 近 {days} 天")
    out.append("")
    out.append(f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}")
    out.append(f"- 统计窗口：{fmt_window(start, now)}（按首封发送时间 `sent.*.at` 归属，含两端）")
    out.append(f"- 数据源：`data/clean/send_state.json`、`bounce_report.csv` + `bounces.json`、"
               "`daily_status.json`、`send_queue_round*.csv`")
    out.append("")

    out.append("## 一、总览")
    out.append("")
    out.append("| 指标 | 窗口内 |")
    out.append("|---|---:|")
    out.append(f"| 首封发送（去重分组） | {all_stats['sent']} |")
    out.append(f"| 退信 | {all_stats['bounced']} |")
    out.append(f"| 退信率 | {all_stats['rate']} |")
    out.append(f"| 回复 | {all_stats['replies']} |")
    out.append(f"| 退订 | {all_stats['opt_out']} |")
    out.append(f"| 待跟进 | {all_stats['pending']} |")
    out.append("")

    daily = load_json(clean / "daily_status.json", {})
    if isinstance(daily, dict) and daily:
        pba = daily.get("pending_by_action") or {}
        pba_txt = " / ".join(f"{k} {v}" for k, v in pba.items()) or "—"
        out.append(f"**累计状态（daily_status.json，巡检于 {daily.get('checked_at', '?')}）**："
                   f"累计发送 {daily.get('sent_total', '?')}，退信 {daily.get('bounce_total', '?')}，"
                   f"退信率 {daily.get('bounce_rate', 0) * 100:.1f}%，"
                   f"队列待发 {daily.get('pending_total', '?')}（{pba_txt}），"
                   f"已跟进 {daily.get('followup_sent_total', '?')}，followup_pending {daily.get('followup_pending', '?')}，"
                   f"失败 {daily.get('failed_total', '?')}。")
        out.append("")

    buckets = st.get("buckets") or {}
    day_rows = []
    for d, b in sorted(buckets.items()):
        dt = parse_dt(d)
        if dt and start.date() <= dt.date() <= now.date():
            day_rows.append((d, b))
    if day_rows:
        out.append("### 窗口内按日发送（send_state.buckets）")
        out.append("")
        out.append("| 日期 | primary 首封 | followup 跟进 | risky 试水 | 合计 |")
        out.append("|---|---:|---:|---:|---:|")
        for d, b in day_rows:
            p_, f_, r_ = int(b.get("primary", 0)), int(b.get("followup", 0)), int(b.get("risky", 0))
            out.append(f"| {d} | {p_} | {f_} | {r_} | {p_ + f_ + r_} |")
        tot = [sum(int(b.get(k, 0)) for _, b in day_rows) for k in ("primary", "followup", "risky")]
        out.append(f"| **合计** | **{tot[0]}** | **{tot[1]}** | **{tot[2]}** | **{sum(tot)}** |")
        out.append("")

    out.append("## 二、按国家")
    out.append("")
    out.extend(table("国家", lambda r: r["country"], ["GB", "NL"]))
    out.append("")
    out.append("## 三、按来源（轮次）")
    out.append("")
    out.extend(table("来源", lambda r: r["round"]))
    out.append("")

    variants = sorted({r["variant"] for r in cohort.values() if r["variant"]})
    if variants:
        out.append("## 四、按主题变体")
        out.append("")
        out.extend(table("主题变体", lambda r: r["variant"] or "未标注"))
        out.append("")
    else:
        out.append("## 四、按主题变体")
        out.append("")
        out.append("（本期发送记录里没有变体字段；`send_state.sent[*]` 或队列行出现 `variant`/"
                   "`subject_variant` 后会自动分表。）")
        out.append("")

    out.append("## 口径说明")
    out.append("")
    out.append("- **发送数**：窗口内首封发送的分组数（`send_state.sent`，剔除 TEST 测试信）；按发送时间归属窗口。")
    out.append("- **退信数 / 退信率**：上述发送分组中已出现在 `bounce_report.csv` 或 `bounces.json` 的数量；"
               "退信率 = 退信数 ÷ 发送数（同队列口径）。")
    out.append("- **回复数**：上述发送分组中有回复记录的数量（来源：`send_state.replies`（若有）、"
               "`data/clean/replies.json`（若有）、以及 `opt_out` 中标注 replied 的记录）。**退订数**为其中要求停止联系的（`send_state.opt_out`），是回复的子集。")
    out.append("- **待跟进数**：已发首封、未退信、未退订、尚未发过跟进的组数（与 `send_mail.py` 跟进池同口径）。")
    out.append("- **来源（轮次）**：取该组最早出现的队列文件（round2 是 round1 的可发视图，仍记 round1；round3 为 12-24 新采集）。")
    out.append("- 本脚本只读，不改 `send_state.json`，不发信。")
    out.append("")

    return "\n".join(out), {"sent": all_stats["sent"], "bounced": all_stats["bounced"],
                            "rate": all_stats["rate"], "pending": all_stats["pending"],
                            "total_sent_ever": total_sent_ever}


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="waimao 指标周报（只读）")
    ap.add_argument("--days", type=int, default=7, help="统计窗口天数，默认 7")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="Markdown 输出路径，默认 data/clean/weekly_report.md")
    ap.add_argument("--now", default="", help="窗口右端时刻（ISO，如 2026-12-29T18:10:00），默认当前时间")
    args = ap.parse_args()

    if args.now:
        now = parse_dt(args.now)
        if now is None:
            raise SystemExit(f"--now 无法解析：{args.now}")
        if len(args.now.strip()) <= 10:
            now = now.replace(hour=23, minute=59, second=59)
    else:
        now = datetime.now()

    report, summary = build_report(CLEAN, args.days, now)
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")
    print(json.dumps({"days": args.days, "window_end": now.isoformat(timespec="minutes"),
                      **summary, "report": str(out_path)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
