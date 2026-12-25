"""首轮抽检（30 条）+ 集团合并去重 + 生成可发送队列。

用法：python workers\qc_and_queue.py
产出：
  data\clean\qc_report_round1.json    抽检明细
  data\clean\send_queue_round1.csv    按集团去重后的首轮发送队列
  data\clean\send_queue_round1.xlsx
"""

import csv
import json
import re
import time
import unicodedata
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept-Language": "en-GB,en;q=0.8,nl;q=0.6",
}
MOBILITY = re.compile(
    r"(rolstoel|scootmobiel|rollator|hulpmiddel|revalidatie|mobiliteit|zorgwinkel|"
    r"wheelchair|mobility|scooter|rollator|walking aid|hoist|patient lift|rehab)", re.I)
PARKED = re.compile(
    r"(domain (is )?for sale|buy this domain|domein naam|this domain|parked|godaddy|sedoparking)", re.I)
GENERIC_MAIL = {
    "gmail.com", "googlemail.com", "hotmail.com", "hotmail.co.uk", "outlook.com", "live.com",
    "yahoo.com", "yahoo.co.uk", "aol.com", "aol.co.uk", "msn.com", "icloud.com", "me.com",
    "btconnect.com", "btinternet.com", "talktalk.net", "sky.com", "virginmedia.com",
    "ntlworld.com", "blueyonder.co.uk", "freeserve.co.uk", "tiscali.co.uk",
    "ziggo.nl", "kpnmail.nl", "online.nl", "planet.nl", "xs4all.nl", "hetnet.nl", "home.nl",
    "quicknet.nl", "upcmail.nl", "telenet.be", "proximus.be",
}
LEGAL = re.compile(r"\b(ltd|limited|b\.?v\.?|bv|nv|gmbh|inc|co|the|group|care)\b", re.I)
# 行业通用词，不能当作集团品牌键，否则会把几十家不相干的门店并成一组
BRAND_STOP = {
    "care", "mobility", "health", "medical", "home", "shop", "services", "service",
    "comfort", "living", "aids", "aid", "rehab", "solutions", "equipment", "supplies",
    "centre", "center", "store", "winkel", "zorg", "thuiszorg", "scootmobiel",
    "rolstoel", "mobiliteit", "revalidatie", "senior", "plus", "mobiel", "outlet",
    "thuiszorgwinkel", "healthcare", "zorgshop", "zorgwinkel", "scootmobiel", "mobilitycare",
}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def norm_name(s: str) -> str:
    return " ".join(LEGAL.sub(" ", norm(s)).split())


def root_domain(url: str) -> str:
    m = re.match(r"https?://([^/:]+)", url or "", re.I)
    if not m:
        return ""
    host = m.group(1).lower().replace("www.", "")
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in {"co", "com", "org", "net"}:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def probe(row: dict) -> dict:
    url = row["website"]
    out = {"id": row["id"], "company": row["company"], "country": row["country"],
           "url": url, "status": 0, "title": "", "domain_ok": False, "kw_hit": False,
           "name_hit": False, "city_hit": False, "parked": False, "email_ok": None,
           "note": ""}
    if not url:
        out["note"] = "no_website"
        return out
    try:
        r = requests.get(url, headers=HEADERS, timeout=18, allow_redirects=True)
        out["status"] = r.status_code
        html = r.text[:400_000]
        t = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        out["title"] = re.sub(r"\s+", " ", t.group(1)).strip()[:90] if t else ""
        text = re.sub(r"<[^>]+>", " ", html).lower()
        out["domain_ok"] = root_domain(r.url) == root_domain(url) or root_domain(url) in r.url.lower()
        out["kw_hit"] = bool(MOBILITY.search(text))
        name = norm_name(row["company"])
        first = next((w for w in name.split() if len(w) >= 4), "")
        out["name_hit"] = first in text if first else False
        out["city_hit"] = norm(row["city"]) in text if row["city"] else False
        out["parked"] = bool(PARKED.search(text[:20_000]))
        dom = row["email"].split("@")[-1].lower()
        if dom:
            site = root_domain(url)
            out["email_ok"] = (dom == site or dom in GENERIC_MAIL or
                               dom.split(".")[0] in site or
                               bool(set(dom.replace(".", " ").split()) & set(site.replace(".", " ").split())) or
                               dom.split(".")[0][:4] in site.replace(".", ""))
        else:
            out["email_ok"] = None
    except Exception as e:  # noqa: BLE001
        out["note"] = type(e).__name__
    return out


def pick_sample(rows: list[dict], n_gb: int, n_nl: int) -> list[dict]:
    gb = [r for r in rows if r["country"] == "GB"]
    nl = [r for r in rows if r["country"] == "NL"]
    step_gb = max(1, len(gb) // n_gb)
    step_nl = max(1, len(nl) // n_nl)
    return gb[::step_gb][:n_gb] + nl[::step_nl][:n_nl]


class UF:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, i: int) -> int:
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def build_groups(rows: list[dict]) -> list[list[dict]]:
    uf = UF(len(rows))
    keys: dict[str, int] = {}
    for i, r in enumerate(rows):
        cands = []
        dom = root_domain(r["website"])
        if dom:
            cands.append("dom:" + dom)
        md = r["email"].split("@")[-1].lower()
        if md and md not in GENERIC_MAIL:
            cands.append("mail:" + md)
        brand = next((w for w in norm_name(r["company"]).split()
                      if len(w) >= 5 and w not in BRAND_STOP), "")
        if brand:
            cands.append(f"brand:{r['country']}:{brand}")
        for k in cands:
            if k in keys:
                uf.union(keys[k], i)
            else:
                keys[k] = i
    groups: dict[int, list[dict]] = {}
    for i, r in enumerate(rows):
        groups.setdefault(uf.find(i), []).append(r)
    return list(groups.values())


def best(row_list: list[dict]) -> dict:
    def score(r):
        return (bool(r["email"]), r["icp_score"], bool(r["phone"]), len(r["website"]))
    return sorted(row_list, key=score, reverse=True)[0]


def main() -> None:
    rows = list(csv.DictReader(open(CLEAN / "leads_uk_nl_200.csv", encoding="utf-8-sig")))
    sample = pick_sample(rows, 15, 15)
    report = []
    for i, r in enumerate(sample, 1):
        rep = probe(r)
        report.append(rep)
        print(f"[{i:02d}/30] {r['id']} {r['company'][:32]:32s} {rep['status']:>4} "
              f"kw={int(rep['kw_hit'])} name={int(rep['name_hit'])} city={int(rep['city_hit'])} "
              f"{rep['note']}")
        time.sleep(0.4)

    ok = [x for x in report if x["status"] == 200]
    blocked = [x for x in report if x["status"] in (401, 403, 429)]
    dead = [x for x in report if x["status"] == 0]
    stats = {
        "sampled": len(report),
        "http_200": len(ok),
        "blocked_by_bot_guard": len(blocked),
        "unreachable": len(dead),
        "kw_hit": sum(1 for x in ok if x["kw_hit"]),
        "name_hit": sum(1 for x in ok if x["name_hit"]),
        "city_hit": sum(1 for x in ok if x["city_hit"]),
        "email_domain_ok": sum(1 for x in report if x["email_ok"] is True),
        "email_domain_bad": [x["id"] for x in report if x["email_ok"] is False],
        "dead": [(x["id"], x["status"], x["note"]) for x in dead],
        "blocked": [x["id"] for x in blocked],
        "parked": [x["id"] for x in report if x["parked"]],
        "kw_miss": [x["id"] for x in ok if not x["kw_hit"]],
        "name_miss": [x["id"] for x in ok if not x["name_hit"]],
    }
    json.dump({"stats": stats, "items": report},
              open(CLEAN / "qc_report_round1.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(stats, ensure_ascii=False, indent=1))

    # ---- 集团合并 ----
    groups = build_groups(rows)
    queue = []
    for gi, g in enumerate(sorted(groups, key=lambda x: -max(int(r["icp_score"]) for r in x)), 1):
        top = best(g)
        has_mail = any(r["email"] for r in g)
        queue.append({
            "group_id": f"G{gi:03d}",
            "group_name": top["company"].strip(),
            "country": top["country"],
            "branches": len(g),
            "branch_ids": ";".join(sorted(r["id"] for r in g)),
            "cities": ";".join(sorted({r["city"] for r in g if r["city"]})),
            "primary_id": top["id"],
            "email": top["email"] if has_mail else "",
            "phone": top["phone"],
            "website": top["website"],
            "icp_score": max(int(r["icp_score"]) for r in g),
            "tier": top["tier"],
            "brands": top["brands_carried"],
            "action": "send" if has_mail else "verify_first",
            "note": "" if has_mail else "无邮箱，先电话/表单补联系人",
        })

    # 抽检中站点拒绝爬虫/超时的，标记到队列备注，发送前人工打开确认
    problems = {x["id"]: ("blocked" if x["status"] in (401, 403, 429) else "unreachable")
                for x in report if x["status"] != 200}
    for q in queue:
        p = problems.get(q["primary_id"])
        if p and not q["note"]:
            q["note"] = "站点拒爬，发送前人工打开确认" if p == "blocked" else "站点超时，发送前人工打开确认"

    with open(CLEAN / "send_queue_round1.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(queue[0].keys()))
        w.writeheader()
        w.writerows(queue)

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font

        wb = Workbook()
        ws = wb.active
        ws.title = "queue"
        ws.append(list(queue[0].keys()))
        for c in ws[1]:
            c.font = Font(bold=True)
        for q in queue:
            ws.append([q[k] for k in queue[0].keys()])
        for col, wd in zip("ABCDEFGHIJKLMNOPQR", [8, 34, 8, 8, 12, 30, 10, 34, 16, 10, 8, 30, 12]):
            ws.column_dimensions[col].width = wd
        ws.freeze_panes = "A2"
        wb.save(CLEAN / "send_queue_round1.xlsx")
        print("xlsx: ok")
    except Exception as e:  # noqa: BLE001
        print("xlsx failed:", e)

    gb = [q for q in queue if q["country"] == "GB"]
    nl = [q for q in queue if q["country"] == "NL"]
    sendable = [q for q in queue if q["action"] == "send"]
    print(json.dumps({
        "groups": len(queue), "GB": len(gb), "NL": len(nl),
        "sendable": len(sendable), "verify_first": len(queue) - len(sendable),
        "merged_collapsed": len(rows) - len(queue),
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
