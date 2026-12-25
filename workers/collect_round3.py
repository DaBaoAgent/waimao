"""第三批名单采集：从厂商公开经销商查询页抓取英国/荷兰康复器材经销商。

数据源（均为公开 dealer locator 页面）：
  NL  Kymco Scootmobielen NL  dealerlocator（scootmobielen.kymco.nl/dealers/）
  GB  Permobil UK dealer locator（hub.permobil.co.uk/dealer-locator，HubSpot 数据行）

处理：与已有队列（round1/round2/round3）按邮箱域 / 官网域 / 公司名去重 → MX+RCPT 预检
      → 生成 data/clean/send_queue_round3.csv（列结构与 round2 一致）

用法：
  python workers/collect_round3.py            # 全流程：采集→校验→建队列
  python workers/collect_round3.py --no-verify  # 跳过邮箱预检（调试）
  python workers/collect_round3.py --queue round4   # 输出到指定轮次（默认自动取下一个空号）
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
import unicodedata
from pathlib import Path

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
RAW = ROOT / "data" / "raw"
RAW.mkdir(parents=True, exist_ok=True)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept-Language": "en-GB,en;q=0.9,nl;q=0.8",
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
GENERIC_MAIL = {
    "gmail.com", "hotmail.com", "outlook.com", "live.com", "yahoo.com", "btconnect.com",
    "ziggo.nl", "kpnmail.nl", "home.nl", "hetnet.nl", "online.nl", "planet.nl", "xs4all.nl",
    "icloud.com", "me.com", "aol.com", "msn.com", "hotmail.co.uk", "live.nl",
}
SOCIAL_RE = re.compile(r"(facebook|linkedin|instagram|youtube|twitter|x\.com|tiktok)", re.I)
VENDOR_DOMAINS = {"kymco.nl", "kymco.com", "permobil.com", "permobil.co.uk"}

POSTCODE_NL = re.compile(r"\b\d{4}\s?[A-Z]{2}\b")
POSTCODE_UK = re.compile(r"\b[A-Z]{1,2}\d{1,2}[A-Z]?\s?\d[A-Z]{2}\b")

BRAND_HINTS = ["kymco", "permobil", "invacare", "sunrise", "quickie", "van os", "meyra",
               "vermeiren", "drive", "pride", "tga", "quingo", "ottobock"]


def clean_text(s: str) -> str:
    return " ".join((s or "").split())


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\b(ltd|limited|b\s?v|bv|gmbh|inc|co|the|nv|vof)\b", " ", s)
    return " ".join(s.split())


def domain_of(url: str) -> str:
    if not url:
        return ""
    url = url.strip()
    if not re.match(r"https?://", url, re.I):
        url = "http://" + url
    m = re.match(r"https?://(?:www\.)?([^/:]+)", url, re.I)
    return m.group(1).lower() if m else ""


def registrable(domain: str) -> str:
    """粗暴二级域：a.b.co.uk -> b.co.uk；用于去重（同集团多门店归并）"""
    d = (domain or "").lower().strip(".")
    parts = d.split(".")
    if len(parts) <= 2:
        return d
    two = {"co.uk", "org.uk", "ac.uk", "com.au"}
    tail = ".".join(parts[-2:])
    if tail in two and len(parts) >= 3:
        return ".".join(parts[-3:])
    return tail


def sanitize_gb_city(city: str) -> str:
    """Permobil 英国地址串无固定分隔，城市字段常混入街道/园区名：能识别则保留，否则取末尾地名。"""
    c = clean_text(city)
    if not c:
        return ""
    bad = re.search(r"\d|\b(road|rd|street|lane|centre|center|park|estate|industrial|business|units?|house|court)\b", c, re.I)
    if len(c.split()) <= 3 and not bad:
        return c
    stop = {"ireland", "kingdom", "scotland", "england", "wales", "antrim", "down", "tyrone", "ltd", "co"}
    toks = [t for t in re.sub(r"[^A-Za-z'\- ]", " ", c).split() if not re.search(r"\d", t)]
    toks = [t for t in toks if t.lower() not in stop]
    return toks[-1].title() if toks else ""


# 明显不是经销商/渠道（厂商、纯评估机构、爱尔兰站点）的条目剔除
NOISE_NAME = re.compile(
    r"(occupational therapy|celtic therapy|adaptiv sports|seating service|consolor|rgk wheelchairs|"
    r"innova care|motus medical|mms medical)", re.I)


def is_noise(r: dict) -> bool:
    if NOISE_NAME.search(r.get("company", "")):
        return True
    addr = r.get("address", "") or ""
    if re.search(r"\b(Cork|Dublin|Mayo|Galway|Limerick|Waterford)\b", addr) and "Northern Ireland" not in addr:
        return True
    return False


def get(url: str, timeout: int = 30, retries: int = 2) -> requests.Response | None:
    for i in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return r
        except Exception:
            time.sleep(0.8 * (i + 1))
    return None


# ---------------- NL: Kymco scootmobielen ----------------

def fetch_kymco_nl() -> list[dict]:
    url = "https://scootmobielen.kymco.nl/dealers/"
    r = get(url, timeout=45)
    if not r:
        return []
    soup = BeautifulSoup(r.text, "lxml")
    out = []
    for div in soup.find_all("div", id=re.compile(r"^marker-\d+$")):
        mid = div.get("id", "").replace("marker-", "")
        title = div.find(id=f"marker-title-{mid}")
        addr = div.find(id=f"marker-address-{mid}")
        content = div.find(id=f"marker-content-{mid}")
        if not title:
            continue
        name = clean_text(title.get_text(" "))
        mail_a = content.find("a", href=re.compile(r"^mailto:", re.I)) if content else None
        email = clean_text(mail_a.get("href", "").split(":", 1)[-1]) if mail_a else ""
        if not email:
            mm = EMAIL_RE.search(content.get_text(" ")) if content else None
            email = mm.group(0) if mm else ""
        email = email.lower().strip()
        tel_a = content.find("a", href=re.compile(r"^tel:", re.I)) if content else None
        phone = clean_text(tel_a.get_text(" ")) if tel_a else ""
        site = ""
        for a in (content.find_all("a", href=True) if content else []):
            h = a.get("href", "")
            if h.startswith("http") and not SOCIAL_RE.search(h) and "kymco" not in h and domain_of(h):
                site = h
                break
        text = clean_text(div.get_text(" ")) + " " + (clean_text(addr.get_text(" ")) if addr else "")
        pc = POSTCODE_NL.search(text)
        postcode = pc.group(0).upper().replace(" ", "") if pc else ""
        city = ""
        if pc:
            tail = text[pc.end():].strip(" ,")
            m = re.match(r"([A-Za-z\u00C0-\u024F'\-\. ]{2,30}?)(?=\s{2,}|$|\s+Tel|\s+\d)", tail)
            if m:
                city = clean_text(m.group(1)).strip(" ,.").title()
        out.append({
            "country": "NL", "company": name, "city": city, "postcode": postcode,
            "phone": phone, "email": email, "website": site,
            "brands_carried": ";".join(sorted({b for b in BRAND_HINTS if b in text.lower()} | {"kymco"})),
            "source": "kymco_nl_dealerlocator", "source_url": url,
        })
    return out


# ---------------- GB: Permobil UK ----------------

def fetch_permobil_uk() -> list[dict]:
    url = "https://hub.permobil.co.uk/dealer-locator"
    r = get(url, timeout=45)
    if not r:
        return []
    soup = BeautifulSoup(r.text, "lxml")
    out = []
    for sc in soup.find_all("script", class_="dealer-row-data"):
        try:
            d = json.loads(sc.string or "{}")
        except Exception:
            continue
        name = clean_text(d.get("hs_name") or d.get("name") or "")
        email = (d.get("email") or "").strip().lower()
        if not name and not email:
            continue
        addr = clean_text(d.get("content") or d.get("address") or "")
        phone = ""
        for k in ("phone", "telephone", "tel", "phone_number"):
            if d.get(k):
                phone = clean_text(str(d[k]))
                break
        site = ""
        for k in ("website", "website_url", "url", "web"):
            v = d.get(k)
            if isinstance(v, str) and v.strip():
                site = v.strip()
                break
        if not site:
            # 有些行把网址写在正文里，如 1ststepmobility.com
            m = re.search(r"\b((?:www\.)?[a-z0-9\-]+\.(?:co\.uk|com|uk|net|org)(?:/[^\s\"<]*)?)\b", addr or "")
            if m and not EMAIL_RE.search(m.group(1)):
                site = "http://" + m.group(1)
        if site and not domain_of(site):
            site = ""
        pc = POSTCODE_UK.search(addr.upper())
        postcode = pc.group(0) if pc else ""
        city = ""
        if postcode:
            before = addr[:pc.start()].strip(" ,")
            city = clean_text(before.split(",")[-1]) if before else ""
        city = sanitize_gb_city(city)
        # 名称去掉分店括号后缀用于合并，但保留门店标注
        raw_txt = json.dumps(d, ensure_ascii=False).lower()
        out.append({
            "country": "GB", "company": name, "city": city, "postcode": postcode,
            "phone": phone, "email": email, "website": site,
            "brands_carried": ";".join(sorted({b for b in BRAND_HINTS if b in raw_txt} | {"permobil"})),
            "source": "permobil_uk_dealerlocator", "source_url": url, "address": addr,
        })
    return out


# ---------------- 去重 / 合并 / 分组 ----------------

def load_existing(exclude: Path | None = None) -> tuple[set[str], set[str], set[str]]:
    """返回 (已有邮箱域, 已有官网根域, 已有公司名) —— 来自所有已有队列 + 退信/已发"""
    doms, sites, names = set(), set(), set()
    for p in sorted(CLEAN.glob("send_queue_round*.csv")):
        if exclude is not None and p.resolve() == exclude.resolve():
            continue  # 重跑同一轮次时不能把自己当历史去重
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            for e in (r.get("email", ""), r.get("prev_email", "")):
                if "@" in e:
                    d = e.split("@")[1].lower()
                    if d not in GENERIC_MAIL:
                        doms.add(d)
                    doms.add(d)
            if r.get("website"):
                sites.add(registrable(domain_of(r["website"])))
            n = norm_name(r.get("group_name", ""))
            if n:
                names.add(n)
    return doms, sites, names


def dedupe(recs: list[dict], ex_doms: set[str], ex_sites: set[str], ex_names: set[str]) -> list[dict]:
    """先按公司（邮箱域/官网域/名称）合并多门店，再剔除与历史队列重复的公司。"""
    groups: dict[str, dict] = {}
    order: list[str] = []
    for r in recs:
        if not r.get("email") and not r.get("website"):
            continue
        ed = r["email"].split("@")[-1] if r.get("email") else ""
        sd = registrable(domain_of(r.get("website", ""))) if r.get("website") else ""
        nm = norm_name(re.sub(r"\s*\([^)]*\)\s*$", "", r.get("company", "")))
        keys = []
        if nm:
            keys.append("n:" + nm)
        if ed and ed not in GENERIC_MAIL:
            keys.append("e:" + registrable(ed))
        if sd and sd not in VENDOR_DOMAINS:
            keys.append("s:" + sd)

        hit = None
        for k in keys:
            if k in groups:
                hit = groups[k]
                break
        if hit is None:
            # 同集团：名称前缀一致（去掉括号分店）
            for k, g in groups.items():
                pass
            g = {
                "country": r["country"],
                "company": re.sub(r"\s*\([^)]*\)\s*$", "", r.get("company", "")).strip() or r.get("company", ""),
                "brands": set(filter(None, r.get("brands_carried", "").split(";"))),
                "emails": [],
                "cities": [],
                "phone": r.get("phone", ""),
                "website": r.get("website", ""),
                "postcode": r.get("postcode", ""),
                "source": r["source"],
                "source_url": r["source_url"],
                "branches": 0,
            }
            groups[keys[0] if keys else "x:" + r["company"] + str(len(groups))] = g
            for k in keys[1:]:
                groups.setdefault(k, g)
            order.append(keys[0] if keys else "x")
            hit = g
        hit["branches"] += 1
        if r.get("email") and r["email"] not in hit["emails"]:
            hit["emails"].append(r["email"])
        if r.get("city") and r["city"] not in hit["cities"]:
            hit["cities"].append(r["city"])
        if not hit.get("phone") and r.get("phone"):
            hit["phone"] = r["phone"]
        if not hit.get("website") and r.get("website"):
            hit["website"] = r["website"]
        hit["brands"] |= set(filter(None, r.get("brands_carried", "").split(";")))

    uniq = list({id(g): g for g in groups.values()}.values())

    out = []
    for g in uniq:
        emails = g["emails"]
        doms = {e.split("@")[-1] for e in emails}
        site = registrable(domain_of(g.get("website", ""))) if g.get("website") else ""
        nm = norm_name(g["company"])
        if any(d in ex_doms for d in doms) or (site and site in ex_sites) or (nm and nm in ex_names):
            continue
        # 选主邮箱：公司域优先，其次角色前缀，再其次第一个
        corp = [e for e in emails if e.split("@")[-1] not in GENERIC_MAIL]
        pool = corp or emails
        # 财务/系统类本地部分不适合做销售首触：有别的地址就不用它
        bad_local = {"crediteuren", "factuur", "debiteuren", "invoice", "invoices", "accounts",
                     "accountspayable", "noreply", "no-reply", "webmaster", "postmaster", "privacy"}
        good = [e for e in pool if e.split("@")[0].lower() not in bad_local]
        pool = good if good else pool

        def score(e: str) -> tuple:
            local = e.split("@")[0]
            role = local in {"info", "sales", "verkoop", "contact", "hallo", "hello", "office",
                             "service", "mail", "admin", "klantenservice", "enquiries"}
            return (0 if role else 1, len(local))

        best = sorted(pool, key=score)[0] if pool else ""
        out.append({
            "country": g["country"],
            "company": g["company"],
            "city": g["cities"][0] if g["cities"] else "",
            "cities": ";".join(g["cities"][:3]),
            "branches": max(1, g["branches"]),
            "email": best,
            "phone": g.get("phone", ""),
            "website": g.get("website", ""),
            "brands_carried": ";".join(sorted(g["brands"])),
            "source": g["source"],
            "source_url": g["source_url"],
            "postcode": g.get("postcode", ""),
        })
    return out


def grade(r: dict) -> tuple[int, str]:
    s = 60  # 来自厂商经销商定位页，品类已确认
    s += 10 if r.get("email") else 0
    s += 8 if r.get("phone") else 0
    s += 8 if r.get("website") else 0
    s += 6 if r.get("city") else 0
    s += 4 if r.get("postcode") else 0
    s = min(100, s)
    tier = "A" if (r.get("email") and (r.get("phone") or r.get("website"))) else ("B" if r.get("email") or r.get("phone") else "C")
    return s, tier


def next_round_no() -> int:
    nums = [int(m.group(1)) for p in CLEAN.glob("send_queue_round*.csv")
            if (m := re.search(r"round(\d+)", p.name))]
    return (max(nums) if nums else 1) + 1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--queue", default="")
    ap.add_argument("--no-verify", action="store_true")
    args = ap.parse_args()

    log: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S")}

    nl = fetch_kymco_nl()
    log["kymco_nl_raw"] = len(nl)
    gb = fetch_permobil_uk()
    log["permobil_uk_raw"] = len(gb)
    recs = nl + gb
    noise = [r for r in recs if is_noise(r)]
    recs = [r for r in recs if not is_noise(r)]
    log["noise_dropped"] = len(noise)

    (RAW / "dealers_round3_raw.json").write_text(
        json.dumps(recs, ensure_ascii=False, indent=2), encoding="utf-8")

    # 轮次号先定，重跑同一轮时要排除自己，避免把自己当历史去重
    rno = int(args.queue.replace("round", "")) if args.queue else next_round_no()
    target_path = CLEAN / f"send_queue_round{rno}.csv"

    ex_doms, ex_sites, ex_names = load_existing(exclude=target_path)
    log["existing_domains"] = len(ex_doms)
    fresh = dedupe(recs, ex_doms, ex_sites, ex_names)
    log["after_dedupe"] = len(fresh)

    # 同一邮箱域/官网域可能残留重复（dedupe 已按 key 并，但不同 key 的公司仍可能撞同一域名）
    seen_d, uniq = set(), []
    for r in fresh:
        k = r["email"].split("@")[-1] if r.get("email") else ""
        k2 = registrable(domain_of(r.get("website", ""))) if r.get("website") else ""
        key = k or k2
        if key and (key in seen_d or (k2 and k2 in seen_d)):
            continue
        if key:
            seen_d.add(key)
        if k2:
            seen_d.add(k2)
        uniq.append(r)
    fresh = uniq
    log["after_domain_uniq"] = len(fresh)

    # 邮箱预检
    ver: dict = {}
    if not args.no_verify and fresh:
        import sys
        sys.path.insert(0, str(ROOT / "workers"))
        from email_verify import verify_many
        ver = verify_many([r["email"] for r in fresh if r.get("email")])
    elif (CLEAN / "email_verify.json").exists():
        ver = json.loads((CLEAN / "email_verify.json").read_text(encoding="utf-8"))

    # 已有最大 group_id（排除本轮目标文件）
    gid_base = 193
    max_gid = 0
    for p in CLEAN.glob("send_queue_round*.csv"):
        if p.resolve() == target_path.resolve():
            continue
        for row in csv.DictReader(open(p, encoding="utf-8-sig")):
            m = re.match(r"G(\d+)$", row.get("group_id", ""))
            if m:
                max_gid = max(max_gid, int(m.group(1)))
    gid = max(max_gid, gid_base - 1)

    rows, skipped = [], []
    for r in fresh:
        st = ver.get(r["email"], {}).get("status", "unverified") if r.get("email") else "no_email"
        if st == "ok":
            action = "send"
        elif st == "catch_all":
            action = "send_risky"
        elif st in ("unreachable", "deferred", "retry"):
            action = "hold"
        else:  # user_unknown / invalid / no_email
            skipped.append({**r, "verify_status": st})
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
            "note": f"round{rno} 新源：{r['source']}（{st}）",
        })
        rows.append(r)

    rows.sort(key=lambda x: (x["country"] != "GB", -x["icp_score"]))
    cols = ["group_id", "group_name", "country", "branches", "cities", "icp_score", "tier", "brands",
            "website", "phone", "email", "email_status", "email_source", "prev_email",
            "bounced_before", "action", "note"]
    out_path = target_path
    from collections import Counter
    if rows:
        with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                r["brands"] = r.get("brands_carried", "")
                w.writerow(r)
    log["queue_file"] = str(out_path) if rows else ""
    log["queued_total"] = len(rows)
    log["queued_by_action"] = dict(Counter(r["action"] for r in rows))
    log["queued_by_country"] = dict(Counter(r["country"] for r in rows))
    log["queued_by_source"] = dict(Counter(r["source"] for r in rows))
    log["skipped_unverifiable"] = len(skipped)
    log["skipped_by_status"] = dict(Counter(s.get("verify_status", "?") for s in skipped))
    (CLEAN / "refill_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(log, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()