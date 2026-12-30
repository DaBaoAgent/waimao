"""第四批名单采集：英国 Living Made Easy（DLF 辅具目录）零售网页 → 新经销商邮箱，并按源记录其余候选的实测结果。

源（2026-12-30 实测）：
  GB  livingmadeeasy.org.uk  产品页 supplier-container 卡片含零售商名、电话、mailto、官网（可用）
  GB  drivingmobility.org.uk PWMS 零售商表（带邮箱）—— Cloudflare 403，记录后跳过
  GB  bhta.com              会员 sitemap 472 条，但详情页为 JS 检索、无会员邮箱，记录后不入队列
  GB  naidex.co.uk          2027 展商页为空壳（列表未发布），/exhibitors 403，/exhibitor-list 404
  NL  for-motion.nl         经销商按省表 65 家，仅名称/地址/电话，无邮箱，只做名录计数
  DE  gelbeseiten / meyra   德国只入名录不发；本次实测 gelbeseiten 需三级下钻、meyra 为 JS，未抓到条目

输出：data/clean/send_queue_round4.csv（列结构与 round3 一致），日志 data/clean/collect_round4_log.json
      action 规则同 round3：ok→send，catch_all→send_risky，unreachable/deferred→hold，其余丢弃。

用法：
  python workers/collect_round4.py --dry-run    # 只抓取+去重并打印统计，不写任何文件、不做 SMTP 预检
  python workers/collect_round4.py              # 全流程：采集→去重→MX/RCPT 预检→写 round4 队列
  python workers/collect_round4.py --no-verify  # 用 email_verify.json 缓存结果，不发起新的 SMTP 探测
  python workers/collect_round4.py --limit 60   # 限制抓取的产品页数（默认 140）
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collect_round3 import (  # noqa: E402
    CLEAN, EMAIL_RE, GENERIC_MAIL, HEADERS, RAW, ROOT, clean_text, domain_of, grade,
    load_existing, norm_name, registrable,
)

SOURCE = "livingmadeeasy_uk"
LME_BASE = "https://livingmadeeasy.org.uk"
LME_CATS = [
    "/category/access-and-mobility/wheelchairs-scooters-and-buggies/scooters",
    "/category/access-and-mobility/wheelchairs-scooters-and-buggies/allterrain-scooters",
    "/category/access-and-mobility/wheelchairs-scooters-and-buggies/powered-wheelchairs",
    "/category/access-and-mobility/wheelchairs-scooters-and-buggies/manual-wheelchairs",
]
UK_POSTCODE = re.compile(r"\b[A-Z]{1,2}\d{1,2}[A-Z]?\s?\d[A-Z]{2}\b")
BRANDS = ["kymco", "permobil", "invacare", "sunrise", "quickie", "van os", "meyra", "vermeiren",
          "pride", "tga", "quingo", "ottobock", "careco", "drive", "mobility"]

_session = requests.Session()
_session.headers.update(HEADERS)


def root_url(url: str) -> str:
    """产品页深链只保留官网根址，队列里 website 一律是根域。"""
    m = re.match(r"(https?://[^/]+)", (url or "").strip(), re.I)
    return m.group(1) + "/" if m else ""


def get(url: str, timeout: int = 25, retries: int = 2) -> requests.Response | None:
    for i in range(retries):
        try:
            r = _session.get(url, timeout=timeout)
            if r.status_code == 200:
                return r
            if r.status_code in (403, 404, 410):
                return None
        except Exception:
            time.sleep(0.8 * (i + 1))
    return None


# ---------------- GB: Living Made Easy 零售网 ----------------

def _lme_product_urls(limit: int) -> list[str]:
    urls: list[str] = []
    for c in LME_CATS:
        r = get(LME_BASE + c)
        if not r:
            continue
        s = BeautifulSoup(r.text, "lxml")
        urls += [a["href"] for a in s.find_all("a", href=True) if "/product/" in a["href"]]
    for i in (1, 2, 3):
        r = get(f"{LME_BASE}/sitemap-{i}.xml", timeout=30)
        if not r:
            continue
        locs = re.findall(r"<loc>([^<]+)</loc>", r.text)
        urls += [u for u in locs if "/product/" in u and re.search(r"scooter|wheelchair", u)]
        if len(urls) >= limit:
            break
    seen, out = set(), []
    for u in urls:
        u = u if u.startswith("http") else LME_BASE + u
        u = u.split("?")[0]
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out[:limit]


def _lme_retailer_from_url(url: str) -> list[dict]:
    r = get(url)
    if not r:
        return []
    s = BeautifulSoup(r.text, "lxml")
    out = []
    for card in s.select("div.supplier-container"):
        h3 = card.find("h3")
        name = clean_text(h3.get_text(" ")) if h3 else ""
        email, phone, site = "", "", ""
        for a in card.find_all("a", href=True):
            h = a["href"].strip()
            if h.lower().startswith("mailto:") and not email:
                email = h.split(":", 1)[1].split("?")[0].strip().lower()
            elif h.lower().startswith("tel:") and not phone:
                phone = clean_text(a.get_text(" ")) or h[4:].strip()
            elif h.startswith("http") and not site:
                site = h
        if not name or not email or EMAIL_RE.fullmatch(email) is None:
            continue
        txt = card.get_text(" ", strip=True)
        out.append({
            "country": "GB", "company": name, "city": "", "postcode": "",
            "phone": phone, "email": email, "website": root_url(site),
            "brands_carried": "", "source": SOURCE, "source_url": url,
            "context": txt[:200],
        })
    return out


def fetch_livingmadeeasy(limit: int = 140) -> list[dict]:
    urls = _lme_product_urls(limit)
    unseen: dict[str, dict] = {}
    for i, u in enumerate(urls, 1):
        for rec in _lme_retailer_from_url(u):
            keep = unseen.setdefault(rec["email"], rec)
            if keep is not rec and rec["company"] and not keep["company"]:
                keep["company"] = rec["company"]
        if i % 25 == 0:
            print(f"  livingmadeeasy {i}/{len(urls)} → 已见 {len(unseen)} 个邮箱", flush=True)
        time.sleep(0.4)
    return list(unseen.values())


# ---------------- 其余源：只探测、记录结论 ----------------

def probe_other_sources() -> dict:
    notes: dict[str, str] = {}
    probes = {
        "drivingmobility_uk": "https://www.drivingmobility.org.uk/useful-information/pwms-trained-retailers/",
        "bhta_members_sitemap": "https://www.bhta.com/bhta_members-sitemap.xml",
        "naidex_exhibitors_2027": "https://www.naidex.co.uk/exhibitors-2027",
        "for_motion_nl_dealers": "https://www.for-motion.nl/artikelen/for-motion-dealers-per-provincie/",
        "gelbeseiten_de": "https://www.gelbeseiten.de/branchenbuch/branche/sanit%c3%a4tshaus/bayern",
        "meyra_de_dealers": "https://www.meyra.de/haendler/",
    }
    for k, u in probes.items():
        try:
            r = _session.get(u, timeout=20)
            body = r.text or ""
            emails = set(EMAIL_RE.findall(body))
            if k == "bhta_members_sitemap":
                notes[k] = f"{r.status_code}，sitemap 会员 {len(re.findall(r'<loc>', body))} 条，但会员页不暴露邮箱（仅 info@bhta.com）"
            elif k == "for_motion_nl_dealers":
                s = BeautifulSoup(body, "lxml")
                rows = sum(max(0, len(t.find_all("tr")) - 1) for t in s.find_all("table"))
                notes[k] = f"{r.status_code}，按省表 {rows} 家经销商，仅有名称/地址/电话，无邮箱"
            elif k == "naidex_exhibitors_2027":
                notes[k] = f"{r.status_code}，页面 {len(body)} 字节，展商列表未发布（JS 空壳）"
            elif k == "meyra_de_dealers":
                notes[k] = f"{r.status_code}，静态页面无经销商条目（JS 地图），德国仅名录不入队列"
            elif k == "gelbeseiten_de":
                notes[k] = f"{r.status_code}，德国黄页需三级下钻（行业→州→市）且入口 410，本次未采"
            else:
                notes[k] = f"{r.status_code}，页面含邮箱 {len(emails)} 个" if r.status_code == 200 else f"{r.status_code}（被拦）"
        except Exception as e:
            notes[k] = f"不可达：{type(e).__name__}"
        time.sleep(0.5)
    return notes


# ---------------- 去重 / 写队列 ----------------

def filter_new(recs: list[dict], ex_doms: set[str], ex_sites: set[str], ex_names: set[str]) -> list[dict]:
    out, seen_d, seen_s, seen_n = [], set(), set(), set()
    for r in recs:
        ed = r["email"].split("@")[-1].lower()
        sd = registrable(domain_of(r.get("website", ""))) if r.get("website") else ""
        nm = norm_name(r.get("company", ""))
        corp_ed = ed if ed not in GENERIC_MAIL else ""
        if (corp_ed and corp_ed in ex_doms) or (sd and sd in ex_sites) or (nm and nm in ex_names):
            continue
        if (corp_ed and corp_ed in seen_d) or (sd and sd in seen_s) or (nm and nm in seen_n):
            continue
        if corp_ed:
            seen_d.add(corp_ed)
        if sd:
            seen_s.add(sd)
        if nm:
            seen_n.add(nm)
        r["brands_carried"] = ";".join(sorted({b for b in BRANDS if b in (r.get("context", "") or "").lower() + " " + (r.get("website", "") or "").lower()}))
        out.append(r)
    return out


def next_gid(target: Path) -> int:
    gid = 0
    for p in CLEAN.glob("send_queue_round*.csv"):
        if p.resolve() == target.resolve():
            continue
        for row in csv.DictReader(open(p, encoding="utf-8-sig")):
            m = re.match(r"G(\d+)$", row.get("group_id", ""))
            if m:
                gid = max(gid, int(m.group(1)))
    return gid


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--limit", type=int, default=140)
    ap.add_argument("--queue", default="4")
    args = ap.parse_args()

    log: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "source": SOURCE}

    recs = fetch_livingmadeeasy(args.limit)
    log["lme_raw"] = len(recs)

    log["other_sources"] = probe_other_sources()

    target = CLEAN / f"send_queue_round{args.queue}.csv"
    ex_doms, ex_sites, ex_names = load_existing(exclude=target)
    log["existing_domains"] = len(ex_doms)
    fresh = filter_new(recs, ex_doms, ex_sites, ex_names)
    log["after_dedupe"] = len(fresh)

    if args.dry_run:
        log["dry_run"] = True
        log["sample"] = [{"company": r["company"], "email": r["email"], "phone": r["phone"], "website": r["website"]} for r in fresh[:10]]
        print(json.dumps(log, ensure_ascii=False, indent=2))
        return

    (RAW / "dealers_round4_raw.json").write_text(json.dumps(fresh, ensure_ascii=False, indent=2), encoding="utf-8")

    ver: dict = {}
    if not args.no_verify and fresh:
        from email_verify import verify_many
        ver = verify_many([r["email"] for r in fresh])
    elif (CLEAN / "email_verify.json").exists():
        ver = json.loads((CLEAN / "email_verify.json").read_text(encoding="utf-8"))

    gid = next_gid(target)
    rows, skipped = [], []
    for r in fresh:
        st = ver.get(r["email"], {}).get("status", "unverified")
        if st == "ok":
            action = "send"
        elif st == "catch_all":
            action = "send_risky"
        elif st in ("unreachable", "deferred", "retry"):
            action = "hold"
        else:
            skipped.append({"email": r["email"], "company": r["company"], "verify_status": st})
            continue
        gid += 1
        score, tier = grade(r)
        r.update({
            "group_id": f"G{gid:03d}",
            "group_name": r["company"],
            "icp_score": score,
            "tier": tier,
            "email_status": st,
            "email_source": r["source"],
            "prev_email": "",
            "bounced_before": 0,
            "action": action,
            "note": f"round{args.queue} 新源：{r['source']}（{st}）",
        })
        rows.append(r)

    rows.sort(key=lambda x: (-x["icp_score"], x["company"]))
    cols = ["group_id", "group_name", "country", "branches", "cities", "icp_score", "tier", "brands",
            "website", "phone", "email", "email_status", "email_source", "prev_email",
            "bounced_before", "action", "note"]
    if rows:
        with open(target, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                r["branches"] = 1
                r["cities"] = r.get("city", "")
                r["brands"] = r.get("brands_carried", "")
                w.writerow(r)

    log["queue_file"] = str(target) if rows else ""
    log["queued_total"] = len(rows)
    log["queued_by_action"] = dict(Counter(r["action"] for r in rows))
    log["skipped_unverifiable"] = len(skipped)
    log["skipped_by_status"] = dict(Counter(s["verify_status"] for s in skipped))
    log["skipped_sample"] = skipped[:10]
    (CLEAN / "collect_round4_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(log, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
