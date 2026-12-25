"""为名单里的公司找回「官网当前公示、可送达」的邮箱，替换 dealer locator 上的通用地址。

流程：抓官网首页 + contact/over-ons 等页面 → 提取 mailto 与正文邮箱 → 过滤厂商域/图片名
      → 逐条 SMTP RCPT 预检 → 选一个最优地址。
输出：data\clean\contacts_fixed.csv（group 级）+ data\clean\email_verify.json（复用缓存）

用法：python workers\fix_contacts.py [--only-bounced] [--limit N]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from email_verify import verify_many  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-GB,en;q=0.9,nl;q=0.8",
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.(?:[A-Za-z]{2,})")
MAILTO_RE = re.compile(r"mailto:([^\"'?>]+)", re.I)

VENDOR_DOMAINS = ("invacare.com", "invacare.nl", "dhcare.co.uk", "vanosmedical.com",
                  "vanosmedical.nl", "sunrise-medical.com", "quickie", "permobil",
                  "directhealthcaregroup.com", "dhg.", "medi.de", "ottobock")

JUNK_LOCAL = {"chosen-sprite", "ajax-loader", "sprite", "loader", "logo", "icon",
              "email", "example", "your", "name", "domain", "test", "sentry"}

ROLE_LOCAL = {"info", "sales", "verkoop", "contact", "hello", "hallo", "office", "service",
              "mail", "shop", "orders", "bestelling", "klantenservice", "customer",
              "customerservice", "enquiries", "enquiry", "admin", "reception", "team",
              "webshop", "verkoop", "orders", "info", "contact-us", "contactus"}

CONTACT_PATHS = ["", "contact", "contact-us", "contactus", "contact.html", "contact-us.html",
                 "contact.php", "contact.aspx", "about", "about-us", "over-ons", "contacteer-ons",
                 "klantenservice", "contact-2", "pages/contact", "en/contact", "contact/",
                 "contactez-nous", "kontakt"]


def domain_of(url: str) -> str:
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    m = re.match(r"https?://(?:www\.)?([^/:]+)", url, re.I)
    return m.group(1).lower() if m else ""


def fetch(url: str, timeout: int = 18) -> str:
    try:
        from curl_cffi import requests as cr
        r = cr.get(url, impersonate="chrome", timeout=timeout, allow_redirects=True,
                   headers={"Accept-Language": "en-GB,en;q=0.9,nl;q=0.8"})
        if r.status_code == 200 and "text" in (r.headers.get("Content-Type") or "text"):
            return r.text
        return ""
    except Exception:
        pass
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
        if r.status_code == 200 and "text" in (r.headers.get("Content-Type") or "text"):
            return r.text
    except Exception:
        pass
    return ""


LINK_RE = re.compile(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', re.I | re.S)
CONTACT_WORD = re.compile(r"contact|over[- ]ons|kontakt|neem contact|get in touch|bereik|"
                          r"klantenservice|customer service|about us|over ons", re.I)


def contact_links(html: str, base: str, dom: str) -> list[str]:
    out = []
    for href, text in LINK_RE.findall(html):
        href = href.strip()
        if href.startswith("mailto:"):
            continue
        if not CONTACT_WORD.search(re.sub(r"<[^>]+>", " ", text)):
            continue
        if href.startswith("/"):
            url = base.rstrip("/") + href
        elif href.startswith("http"):
            url = href
        else:
            continue
        if dom not in domain_of(url):
            continue
        if url not in out:
            out.append(url)
    return out[:6]


def crawl_company(company: str, website: str, old_email: str) -> dict:
    dom = domain_of(website)
    if not dom:
        return {"company": company, "website": website, "best": "", "candidates": [], "pages": 0}
    home = ""
    for base in (f"https://{dom}", f"http://{dom}"):
        home = fetch(base)
        if home:
            base_used = base
            break
    else:
        return {"company": company, "website": website, "best": "", "candidates": [], "pages": 0}

    cands = extract_mails(home, dom)
    pages = 1
    urls = contact_links(home, base_used, dom)
    for g in CONTACT_PATHS:
        if g and len(urls) < 8:
            urls.append(base_used + "/" + g)
    for url in urls[:8]:
        html = fetch(url)
        if not html:
            continue
        pages += 1
        cands += extract_mails(html, dom)
        if len(cands) >= 6:
            break
    cands = rank(list(dict.fromkeys(cands)), dom)
    if old_email and old_email.lower() in cands:
        cands.remove(old_email.lower())
        cands.insert(0, old_email.lower())
    return {"company": company, "website": website, "best": cands[0] if cands else "",
            "candidates": cands[:5], "pages": pages}


def extract_mails(html: str, own: str) -> list[str]:
    found = []
    for m in MAILTO_RE.findall(html):
        m = m.split("?")[0].strip().rstrip(".")
        if EMAIL_RE.fullmatch(m):
            found.append(m.lower())
    for m in EMAIL_RE.findall(html):
        found.append(m.lower().strip(".,;:()<>'\""))

    out = []
    for m in dict.fromkeys(found):
        if not m or m.count("@") != 1:
            continue
        local, dom = m.split("@")
        if any(v in dom for v in VENDOR_DOMAINS):
            continue
        if re.search(r"\.(png|jpe?g|gif|svg|webp|css|js)$", m):
            continue
        if local in JUNK_LOCAL or "example" in dom or "sentry" in dom:
            continue
        if len(local) > 30 or re.search(r"^\d+x$|@2x", local):
            continue
        out.append(m)
    # 自家域优先，其余保留作备选
    same = [m for m in out if m.split("@")[1].endswith(own)]
    other = [m for m in out if m not in same]
    return same + other


def rank(mails: list[str], own: str) -> list[str]:
    def score(m: str) -> tuple:
        local, dom = m.split("@")
        own_match = 0 if dom.endswith(own) else 1
        role = 0 if local.split("+")[0] in ROLE_LOCAL else (1 if re.match(r"(info|sales|contact|shop|office)", local) else 2)
        free = 1 if dom in ("gmail.com", "hotmail.com", "btinternet.com", "yahoo.com",
                            "outlook.com", "aol.com", "msn.com", "tiscali.co.uk", "fsmail.net") else 0
        return (own_match, role, free, len(local))
    return sorted(mails, key=score)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only-bounced", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    qpath = CLEAN / "send_queue_round1.csv"
    rows = list(csv.DictReader(open(qpath, encoding="utf-8-sig")))
    st = json.loads((CLEAN / "send_state.json").read_text(encoding="utf-8"))
    sent = set(st["sent"].keys())

    bounced = set()
    bp = CLEAN / "bounces.json"
    if bp.exists():
        b = json.loads(bp.read_text(encoding="utf-8"))
        bounced = {i["rcpt"].lower() for i in b["items"] if i.get("rcpt")}

    targets = []
    for r in rows:
        if args.only_bounced:
            if (r.get("email") or "").lower() in bounced:
                targets.append(r)
        elif r["group_id"] not in sent:
            targets.append(r)
    if args.limit:
        targets = targets[:args.limit]
    print(f"待重找 {len(targets)} 组（bounced={len(bounced)}）")

    with ThreadPoolExecutor(max_workers=8) as ex:
        crawled = list(ex.map(lambda r: crawl_company(r["group_name"], r["website"], r.get("email", "")), targets))

    all_cands = [c for r in crawled for c in r["candidates"]]
    verify_many(all_cands, workers=5)
    res = json.loads((CLEAN / "email_verify.json").read_text(encoding="utf-8"))

    out = []
    for row, c in zip(targets, crawled):
        ok = [m for m in c["candidates"] if res.get(m, {}).get("status") in ("ok", "catch_all")]
        best = ok[0] if ok else ""
        out.append({
            "group_id": row["group_id"], "group_name": row["group_name"], "country": row["country"],
            "old_email": row.get("email", ""), "best_email": best,
            "best_status": res.get(best, {}).get("status", "") if best else "none",
            "candidates": ";".join(c["candidates"]), "pages": c["pages"],
            "website": row["website"],
        })

    op = CLEAN / "contacts_fixed.csv"
    with open(op, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()) if out else [])
        w.writeheader()
        w.writerows(out)
    good = sum(1 for r in out if r["best_email"])
    print(f"抓到可用新邮箱 {good}/{len(out)} -> {op}")


if __name__ == "__main__":
    main()
