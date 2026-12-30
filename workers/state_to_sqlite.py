"""把运行态 JSON/CSV 一次性导入 SQLite 镜像读模型（只读源文件，不写回任何 JSON）。

JSON 仍是唯一写源：本脚本只读取 data\\clean 下的
  send_state.json、send_queue_round*.csv、bounce_report.csv、bounces.json、replies.json
全量重建 data\\clean\\waimao_state.db（先写 .tmp 再原子替换，失败不动原库，可重复执行）。

表结构（每次全量重建，幂等）：
  meta       构建时间与源文件统计
  groups     名单维度：group_id 主键，国家、邮箱、action、来源轮次(round=最早出现轮次)、最近轮次(last_round)
  sends      首封发送：group_id 主键，email、sent_at、mid、kind(primary/risky)、variant(A/B，可空)
  followups  第二封跟进：group_id 主键，email、sent_at、mid
  followups2 第三封跟进：group_id 主键，email、sent_at、mid
  replies    收件箱回复（replies.json items）：mid 主键，group_id、email、class(opt_out/auto_reply/reply)、needs_human、stage、snippet…
  opt_out    退订：group_id 主键，email、at、reason、reply_mid、source
  bounces    退信：bounce_key 主键，source(bounce_report/bounces_json)、group_id、email、bounce_time、reason、diag、detail
  v_group_status  便捷视图：每组的发送/跟进/退信/退订/回复计数

用法：
  python workers\\state_to_sqlite.py --dry-run     # 只解析校验，不写库
  python workers\\state_to_sqlite.py               # 重建 data\\clean\\waimao_state.db
  python workers\\state_to_sqlite.py --db D:\\@kaifa\\waimao\\data\\clean\\waimao_state.db
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
DEFAULT_DB = CLEAN / "waimao_state.db"
SCHEMA_VERSION = "1"

DDL = """
CREATE TABLE meta (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE groups (
  group_id TEXT PRIMARY KEY,
  company TEXT,
  country TEXT,
  email TEXT,
  email_status TEXT,
  action TEXT,
  tier TEXT,
  icp_score INTEGER,
  round TEXT,               -- 该组最早出现的队列轮次（来源口径）
  last_round TEXT,          -- 该组最后出现的队列轮次（可发视图）
  branches INTEGER,
  cities TEXT,
  website TEXT,
  brands TEXT,
  note TEXT
);

CREATE TABLE sends (
  group_id TEXT PRIMARY KEY,
  email TEXT,
  sent_at TEXT,
  mid TEXT,
  kind TEXT,
  variant TEXT
);

CREATE TABLE followups (
  group_id TEXT PRIMARY KEY,
  email TEXT,
  sent_at TEXT,
  mid TEXT
);

CREATE TABLE followups2 (
  group_id TEXT PRIMARY KEY,
  email TEXT,
  sent_at TEXT,
  mid TEXT
);

CREATE TABLE replies (
  mid TEXT PRIMARY KEY,
  group_id TEXT,
  email TEXT,
  from_addr TEXT,
  subject TEXT,
  received_date TEXT,
  stage TEXT,
  class TEXT,
  needs_human INTEGER,
  snippet TEXT,
  handled_at TEXT,
  action TEXT
);

CREATE TABLE opt_out (
  group_id TEXT PRIMARY KEY,
  email TEXT,
  at TEXT,
  reason TEXT,
  reply_mid TEXT,
  reply_date TEXT,
  source TEXT
);

CREATE TABLE bounces (
  bounce_key TEXT PRIMARY KEY,
  source TEXT,              -- bounce_report | bounces_json
  group_id TEXT,
  email TEXT,
  company TEXT,
  country TEXT,
  bounce_time TEXT,
  reason TEXT,
  diag TEXT,
  detail TEXT
);

CREATE INDEX idx_sends_sent_at ON sends(sent_at);
CREATE INDEX idx_followups_sent_at ON followups(sent_at);
CREATE INDEX idx_followups2_sent_at ON followups2(sent_at);
CREATE INDEX idx_replies_group ON replies(group_id);
CREATE INDEX idx_opt_out_group ON opt_out(group_id);
CREATE INDEX idx_bounces_group ON bounces(group_id);
CREATE INDEX idx_bounces_email ON bounces(email);
CREATE INDEX idx_groups_country ON groups(country);

CREATE VIEW v_group_status AS
SELECT g.group_id,
       g.company,
       g.country,
       g.action AS queue_action,
       g.round,
       s.email AS send_email,
       s.sent_at,
       s.kind,
       s.variant,
       CASE WHEN s.group_id IS NULL THEN 0 ELSE 1 END AS sent,
       CASE WHEN f1.group_id IS NULL THEN 0 ELSE 1 END AS followup1,
       CASE WHEN f2.group_id IS NULL THEN 0 ELSE 1 END AS followup2,
       CASE WHEN b.group_id IS NULL THEN 0 ELSE 1 END AS bounced,
       CASE WHEN o.group_id IS NULL THEN 0 ELSE 1 END AS opted_out,
       COALESCE(r.reply_total, 0) AS reply_total,
       COALESCE(r.reply_human, 0) AS reply_human
FROM groups g
LEFT JOIN sends s ON s.group_id = g.group_id
LEFT JOIN followups f1 ON f1.group_id = g.group_id
LEFT JOIN followups2 f2 ON f2.group_id = g.group_id
LEFT JOIN (SELECT DISTINCT group_id FROM bounces WHERE group_id IS NOT NULL) b ON b.group_id = g.group_id
LEFT JOIN opt_out o ON o.group_id = g.group_id
LEFT JOIN (
  SELECT group_id,
         COUNT(*) AS reply_total,
         SUM(CASE WHEN needs_human = 1 THEN 1 ELSE 0 END) AS reply_human
  FROM replies WHERE group_id IS NOT NULL GROUP BY group_id
) r ON r.group_id = g.group_id;
"""


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def to_int(v):
    try:
        return int(str(v).strip())
    except Exception:
        return None


def load_queues(clean: Path):
    rows: dict[str, dict] = {}
    origin: dict[str, str] = {}
    last: dict[str, str] = {}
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
                last[gid] = rnd
                r["_round_origin"] = origin[gid]
                r["_round_last"] = rnd
                rows[gid] = r
    return rows, origin, last


def load_bounce_report(clean: Path):
    p = clean / "bounce_report.csv"
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def build(clean: Path) -> dict:
    st = load_json(clean / "send_state.json", {})
    queues, origin, last = load_queues(clean)
    rep = load_json(clean / "replies.json", {"items": []})
    bj = load_json(clean / "bounces.json", {"items": []})
    br = load_bounce_report(clean)

    sent = st.get("sent") or {}
    followups = st.get("followups") or {}
    followups2 = st.get("followups2") or {}
    opt_out = st.get("opt_out") or {}
    replies = [i for i in (rep.get("items") or []) if isinstance(i, dict)]
    bjson_items = [i for i in (bj.get("items") or []) if isinstance(i, dict)]

    # 邮箱 → group_id 反查（给没有 group_id 的退信补归属）
    email_to_gid: dict[str, str] = {}
    for gid, r in queues.items():
        if r.get("email"):
            email_to_gid.setdefault(r["email"].strip().lower(), gid)
    for d in (sent, followups, followups2, opt_out):
        for gid, v in d.items():
            if isinstance(v, dict) and v.get("email"):
                email_to_gid.setdefault(str(v["email"]).strip().lower(), gid)

    bounce_country = {r.get("group_id"): r.get("country") for r in br if r.get("group_id") and r.get("country")}
    bounce_company = {r.get("group_id"): r.get("company") for r in br if r.get("group_id")}

    # ---- groups：队列 + 发送状态/退订/回复里出现过的所有组 ----
    all_gids: list[str] = list(queues.keys())
    seen_gids = set(all_gids)
    for src in (sent, followups, followups2, opt_out):
        for gid in src:
            if gid not in seen_gids:
                seen_gids.add(gid)
                all_gids.append(gid)
    for it in bjson_items:
        gid = it.get("group_id") or email_to_gid.get(str(it.get("rcpt", "")).strip().lower())
        if gid and gid not in seen_gids:
            seen_gids.add(gid)
            all_gids.append(gid)
    for it in replies:
        gid = it.get("group_id") or email_to_gid.get(str(it.get("email", "")).strip().lower())
        if gid and gid not in seen_gids:
            seen_gids.add(gid)
            all_gids.append(gid)

    groups = []
    for gid in all_gids:
        q = queues.get(gid, {})
        s = sent.get(gid) if isinstance(sent.get(gid), dict) else {}
        email = (q.get("email") or s.get("email") or bounce_email_for(gid, br, bjson_items, email_to_gid) or "")
        groups.append({
            "group_id": gid,
            "company": q.get("group_name") or bounce_company.get(gid) or "",
            "country": (q.get("country") or bounce_country.get(gid) or "").upper() or None,
            "email": email,
            "email_status": q.get("email_status") or "",
            "action": q.get("action") or "",
            "tier": q.get("tier") or "",
            "icp_score": to_int(q.get("icp_score")),
            "round": origin.get(gid) or "",
            "last_round": last.get(gid) or "",
            "branches": to_int(q.get("branches")),
            "cities": q.get("cities") or "",
            "website": q.get("website") or "",
            "brands": q.get("brands") or "",
            "note": q.get("note") or "",
        })

    # ---- sends ----
    sends = []
    for gid, v in sent.items():
        if not isinstance(v, dict):
            continue
        sends.append({
            "group_id": gid,
            "email": v.get("email") or "",
            "sent_at": v.get("at") or "",
            "mid": v.get("mid") or "",
            "kind": v.get("kind") or "",
            "variant": v.get("variant") or None,
        })

    # ---- followups / followups2 ----
    def stage_rows(d: dict) -> list[dict]:
        out = []
        for gid, v in d.items():
            if not isinstance(v, dict):
                continue
            out.append({"group_id": gid, "email": v.get("email") or "",
                        "sent_at": v.get("at") or "", "mid": v.get("mid") or ""})
        return out

    fu1 = stage_rows(followups)
    fu2 = stage_rows(followups2)

    # ---- replies ----
    reply_rows = []
    seen_mid = set()
    for it in replies:
        mid = str(it.get("mid") or "").strip()
        gid = it.get("group_id") or email_to_gid.get(str(it.get("email", "")).strip().lower()) or ""
        if not mid:
            mid = f"<noid-{gid or it.get('email', '?')}-{it.get('date', '')}>"
        key = mid
        n = 1
        while key in seen_mid:
            n += 1
            key = f"{mid}#{n}"
        seen_mid.add(key)
        reply_rows.append({
            "mid": key,
            "group_id": gid or None,
            "email": it.get("email") or "",
            "from_addr": it.get("from") or "",
            "subject": it.get("subject") or "",
            "received_date": it.get("date") or "",
            "stage": it.get("stage") or "",
            "class": it.get("class") or "",
            "needs_human": 1 if it.get("needs_human") else 0,
            "snippet": it.get("snippet") or "",
            "handled_at": it.get("handled_at") or "",
            "action": it.get("action") or "",
        })

    # ---- opt_out ----
    opt_rows = []
    for gid, v in opt_out.items():
        v = v if isinstance(v, dict) else {}
        opt_rows.append({
            "group_id": gid,
            "email": v.get("email") or "",
            "at": v.get("at") or "",
            "reason": v.get("reason") or "",
            "reply_mid": v.get("reply_mid") or "",
            "reply_date": v.get("reply_date") or "",
            "source": v.get("source") or "",
        })

    # ---- bounces ----
    bounce_rows = []
    for i, r in enumerate(br, 1):
        bounce_rows.append({
            "bounce_key": f"report:{i:03d}",
            "source": "bounce_report",
            "group_id": r.get("group_id") or None,
            "email": (r.get("email") or "").strip().lower(),
            "company": r.get("company") or "",
            "country": (r.get("country") or "").upper() or None,
            "bounce_time": r.get("sent_at") or "",
            "reason": r.get("reason") or "",
            "diag": "",
            "detail": r.get("detail") or "",
        })
    for i, it in enumerate(bjson_items, 1):
        rcpt = str(it.get("rcpt") or "").strip().lower()
        gid = it.get("group_id") or email_to_gid.get(rcpt) or None
        bounce_rows.append({
            "bounce_key": f"json:{i:03d}",
            "source": "bounces_json",
            "group_id": gid,
            "email": rcpt,
            "company": bounce_company.get(gid, "") if gid else "",
            "country": (bounce_country.get(gid) or "").upper() or None,
            "bounce_time": it.get("date") or "",
            "reason": it.get("reason") or "",
            "diag": it.get("diag") or "",
            "detail": it.get("snippet") or "",
        })

    meta = {
        "schema_version": SCHEMA_VERSION,
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "source_state_file": "data/clean/send_state.json",
        "source_queues": ",".join(sorted({v for v in origin.values()})),
        "sent_total": str(len(sends)),
        "followups_total": str(len(fu1)),
        "followups2_total": str(len(fu2)),
        "replies_total": str(len(reply_rows)),
        "opt_out_total": str(len(opt_rows)),
        "bounce_report_rows": str(len(br)),
        "bounces_json_items": str(len(bjson_items)),
        "groups_total": str(len(groups)),
    }
    return {"meta": meta, "groups": groups, "sends": sends, "followups": fu1,
            "followups2": fu2, "replies": reply_rows, "opt_out": opt_rows, "bounces": bounce_rows}


def bounce_email_for(gid: str, br: list[dict], bjson_items: list[dict], email_to_gid: dict) -> str:
    for r in br:
        if r.get("group_id") == gid and r.get("email"):
            return r["email"].strip().lower()
    for it in bjson_items:
        if it.get("group_id") == gid and it.get("rcpt"):
            return str(it["rcpt"]).strip().lower()
    return ""


def validate(data: dict) -> list[str]:
    problems = []
    gids = {g["group_id"] for g in data["groups"]}
    for tbl in ("sends", "followups", "followups2", "opt_out"):
        for row in data[tbl]:
            if row["group_id"] not in gids:
                problems.append(f"{tbl}: group_id {row['group_id']} 不在 groups 里")
    for row in data["replies"]:
        if row.get("group_id") and row["group_id"] not in gids:
            problems.append(f"replies: group_id {row['group_id']} 不在 groups 里")
    b_gids = [g for g in ({r["group_id"] for r in data["bounces"] if r.get("group_id")}) if g not in gids]
    if b_gids:
        problems.append(f"bounces: 未登记的 group_id {b_gids[:5]}")
    return problems


def write_db(db_path: Path, data: dict) -> None:
    tmp = db_path.with_name(db_path.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    try:
        con.executescript(DDL)
        con.executemany("INSERT INTO meta(key,value) VALUES(?,?)", list(data["meta"].items()))

        gcols = ["group_id", "company", "country", "email", "email_status", "action", "tier",
                 "icp_score", "round", "last_round", "branches", "cities", "website", "brands", "note"]
        con.executemany(f"INSERT INTO groups({','.join(gcols)}) VALUES({','.join('?' * len(gcols))})",
                        [[g[c] for c in gcols] for g in data["groups"]])

        scols = ["group_id", "email", "sent_at", "mid", "kind", "variant"]
        con.executemany(f"INSERT INTO sends({','.join(scols)}) VALUES({','.join('?' * len(scols))})",
                        [[s[c] for c in scols] for s in data["sends"]])

        fcols = ["group_id", "email", "sent_at", "mid"]
        for tbl in ("followups", "followups2"):
            con.executemany(f"INSERT INTO {tbl}({','.join(fcols)}) VALUES({','.join('?' * len(fcols))})",
                            [[r[c] for c in fcols] for r in data[tbl]])

        rcols = ["mid", "group_id", "email", "from_addr", "subject", "received_date", "stage",
                 "class", "needs_human", "snippet", "handled_at", "action"]
        con.executemany(f"INSERT INTO replies({','.join(rcols)}) VALUES({','.join('?' * len(rcols))})",
                        [[r[c] for c in rcols] for r in data["replies"]])

        ocols = ["group_id", "email", "at", "reason", "reply_mid", "reply_date", "source"]
        con.executemany(f"INSERT INTO opt_out({','.join(ocols)}) VALUES({','.join('?' * len(ocols))})",
                        [[r[c] for c in ocols] for r in data["opt_out"]])

        bcols = ["bounce_key", "source", "group_id", "email", "company", "country",
                 "bounce_time", "reason", "diag", "detail"]
        con.executemany(f"INSERT INTO bounces({','.join(bcols)}) VALUES({','.join('?' * len(bcols))})",
                        [[r[c] for c in bcols] for r in data["bounces"]])
        con.commit()
    finally:
        con.close()
    os.replace(tmp, db_path)


def db_counts(db_path: Path) -> dict:
    con = sqlite3.connect(db_path)
    try:
        out = {}
        for t in ("groups", "sends", "followups", "followups2", "replies", "opt_out", "bounces"):
            out[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        out["view_rows"] = con.execute("SELECT COUNT(*) FROM v_group_status").fetchone()[0]
        return out
    finally:
        con.close()


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="把运行态 JSON/CSV 导入 SQLite 镜像读模型（只读源文件）")
    ap.add_argument("--dry-run", action="store_true", help="只解析校验并打印统计，不写库")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 输出路径，默认 data/clean/waimao_state.db")
    ap.add_argument("--clean-dir", default=str(CLEAN), help="数据源目录，默认 data/clean")
    args = ap.parse_args()

    clean = Path(args.clean_dir)
    data = build(clean)
    problems = validate(data)
    counts = {k: len(v) for k, v in data.items() if k != "meta"}

    if problems:
        print("校验失败：")
        for p in problems[:20]:
            print("  -", p)
        raise SystemExit(1)

    if args.dry_run:
        print(json.dumps({"dry_run": True, "counts": counts,
                          "meta": data["meta"]}, ensure_ascii=False, indent=1))
        print("（dry-run：未写库）")
        return

    db_path = Path(args.db)
    if not db_path.is_absolute():
        db_path = ROOT / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    write_db(db_path, data)
    got = db_counts(db_path)
    expect = {"groups": counts["groups"], "sends": counts["sends"], "followups": counts["followups"],
              "followups2": counts["followups2"], "replies": counts["replies"],
              "opt_out": counts["opt_out"], "bounces": counts["bounces"]}
    if any(got[k] != v for k, v in expect.items()):
        print("写入后行数不一致：", json.dumps({"expect": expect, "got": got}, ensure_ascii=False))
        raise SystemExit(1)
    print(json.dumps({"db": str(db_path), "counts": got, "built_at": data["meta"]["built_at"]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
