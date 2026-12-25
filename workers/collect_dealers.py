"""首批英国/荷兰康复器材经销商名单采集 v2

数据源（均为公开的经销商查询页 / B2B 公开商务信息）：
  UK  DHCare GB（原 Invacare UK）dealer locator 全量
  NL  Invacare NL dealer locator（156 个节点）
  NL  Van Os Medical 分省经销商页（12 省，抓官网后补名称与邮箱）
  NL  Direct Healthcare Group NL 经销商名单

输出：
  data/raw/*.json
  data/clean/leads_uk_nl_200.csv / .xlsx
  data/clean/collect_log.json

用法：python workers/collect_dealers.py
"""

import csv
import json
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
CLEAN = ROOT / "data" / "clean"
RAW.mkdir(parents=True, exist_ok=True)
CLEAN.mkdir(parents=True, exist_ok=True)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept-Language": "en-GB,en;q=0.9,nl;q=0.8",
}

UK_URL = (
    "https://www.dhcare.co.uk/dealer-locator"
    "?distance%5Bvalue%5D=100000"
    "&distance%5Bsource_configuration%5D%5Borigin_address%5D=London"
)
NL_INDEX = "https://www.invacare.nl/nl/dealerlocator"
NL_DHG = "https://www.directhealthcaregroup.com/nl/contact/"
VANOS_PROVINCES = [
    "noord-holland", "zuid-holland", "noord-brabant", "gelderland", "utrecht",
    "overijssel", "friesland", "groningen", "drenthe", "zeeland", "flevoland", "limburg",
]

POSTCODE_UK = re.compile(r"\b[A-Z]{1,2}\d{1,2}[A-Z]?\s?\d[A-Z]{2}\b")
POSTCODE_NL = re.compile(r"\b\d{4}\s?[A-Z]{2}\b")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.(?:[A-Za-z]{2,})")
PHONE_NL = re.compile(r"(?:T:|Tel\.?|Telefoon:?)\s*([0-9\-\s()]{9,20})")

VENDOR_DOMAINS = {
    "invacare.com", "invacare.nl", "dhcare.co.uk", "directhealthcaregroup.com",
    "vanosmedical.nl", "vanosmedical.com", "revamed.com",
}
SOCIAL = re.compile(r"(facebook|linkedin|instagram|youtube|twitter|x\.com|tiktok)", re.I)

# 厂商自有站点（竞品或品牌直销），不作为渠道名单
MANUFACTURER_DOMAINS = {
    "meyra.nl", "meyra.de", "invacare.com", "invacare.nl", "invacare.co.uk",
    "sunrisemedical.com", "sunrisemedical.co.uk", "permobil.com", "ottobock.com",
    "pridemobility.com", "pridemobility.co.uk", "drivemedical.com", "drive devilbiss",
    "vermeiren.com", "medema.dk", "vanosmedical.nl", "vanosmedical.com", "revamed.com",
}

# 判断站点是否真做移动辅具/康复用品（过滤联系人页面上的无关外链）
MOBILITY_KW = re.compile(
    r"(rolstoel|scootmobiel|hulpmiddel|zorgwinkel|revalidatie|mobiliteit|rollator|"
    r"wheelchair|mobility|scooter|rehab|patient lift|hoog-laag|verpleegbed)", re.I)

# 必须是"在卖"的渠道站，不是资讯或品牌宣传页
RETAIL_KW = re.compile(
    r"(winkel|webshop|shop|dealer|showroom|verhuur|thuiszorg|verkoop|store|leverancier|"
    r"stockist|retailer|supplier)", re.I)

# 公共邮箱服务商，不能用来做公司唯一键（不同公司会共用）
GENERIC_MAIL = {
    "gmail.com", "hotmail.com", "outlook.com", "live.com", "yahoo.com", "btconnect.com",
    "ziggo.nl", "kpnmail.nl", "online.nl", "planet.nl", "xs4all.nl", "telenet.be",
    "icloud.com", "me.com", "aol.com", "msn.com",
}
BRAND_HINTS = [
    "invacare", "sunrise", "permobil", "ottobock", "pride", "drive devilbiss",
    "quickie", "küschall", "kusschall", "sterling", "tga", "van os", "benoit",
    "triride", "decon", "alber", "meyra", "medema", "vermeiren", "breezy", "robooter",
]


def clean_text(s: str) -> str:
    return " ".join((s or "").split())


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\b(ltd|limited|b\s?v|bv|gmbh|inc|co|the|nv)\b", " ", s)
    return " ".join(s.split())


def domain_of(url: str) -> str:
    if not url:
        return ""
    m = re.match(r"https?://(?:www\.)?([^/:]+)", url, re.I)
    return m.group(1).lower() if m else ""


def pick_email(text: str, own_domain: str = "") -> str:
    mails = [m.lower().strip(".,;:()<>'\"") for m in EMAIL_RE.findall(text)]
    junk_local = {"chosen-sprite", "ajax-loader", "sprite", "loader", "logo", "icon"}
    mails = [
        m for m in dict.fromkeys(mails)
        if m and not m.endswith(tuple("." + d for d in VENDOR_DOMAINS))
        and not re.search(r"\.(png|jpe?g|gif|svg|webp|css|js)$", m)
        and m.split("@")[0] not in junk_local
    ]
    if not mails:
        return ""
    if own_domain:
        same = [m for m in mails if m.split("@")[-1].endswith(own_domain)]
        if same:
            return same[0]
    generic = [m for m in mails if m.split("@")[0] in
               {"info", "sales", "verkoop", "contact", "hello", "hallo", "office", "service", "mail"}]
    return (generic or mails)[0]


def get(url: str, timeout: int = 30, retries: int = 2) -> requests.Response | None:
    for i in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return r
        except Exception:
            time.sleep(0.6 * (i + 1))
    return None


NL_CITY_RE = re.compile(
    r"\d{4}\s?[A-Z]{2}\s+([A-Z][A-Za-z\u00C0-\u024F'\-]+"
    r"(?:\s+(?:aan|den|de|van|der|het|op|bij|tot|Ter|ten)?\s*[A-Z][A-Za-z\u00C0-\u024F'\-]*){0,3})"
)


def nl_city(text: str) -> str:
    """荷兰地址格式为「街道 门牌, 1234 AB 城市」，城市紧跟邮编"""
    m = NL_CITY_RE.search(text or "")
    if not m:
        return ""
    city = clean_text(m.group(1))
    city = re.split(r"\s+(?:Nederland|Netherlands|The\s+Netherlands)\b", city, flags=re.I)[0]
    junk = {"proefrit", "direct", "plan", "maak", "open", "telefoonnummer", "telefoon", "tel",
            "btw", "locatie", "nieuw", "gebruikt", "scootmobiel", "scootmobielen", "winkel",
            "webshop", "showroom", "home", "welkom", "contact", "info", "gratis", "vandaag",
            "bestel", "huur", "koop", "verkoop", "aanbieding", "openingstijden", "afspraak",
            "bezoek", "email", "e-mail", "mail", "fax"}
    link = {"en", "aan", "op", "den", "der", "van", "ter", "bij", "tot"}
    keep = []
    for tok in city.split():
        low = tok.lower().strip(":,")
        if low in junk or ":" in tok or len(low) <= 1 or re.fullmatch(r"\d+[a-zA-Z]?", low):
            break
        keep.append(tok)
        if len(keep) >= 2 and low not in link:
            break
    # 去掉尾部的连接词
    while keep and keep[-1].lower() in link:
        keep.pop()
    return clean_text(" ".join(keep))


# ---------------- UK ----------------

def fetch_uk() -> list[dict]:
    r = get(UK_URL, timeout=45)
    if not r:
        return []
    pops = re.findall(r'"popup":\{"value":"((?:[^"\\]|\\.)*)"', r.text)
    out = []
    for p in pops:
        try:
            card = json.loads('"' + p + '"')
        except json.JSONDecodeError:
            continue
        soup = BeautifulSoup(card, "lxml")
        name_tag = soup.find("h3")
        name = clean_text(name_tag.get_text(" ")) if name_tag else ""
        if not name:
            continue

        fields = {}
        for div in soup.find_all("div", class_=lambda c: c and "views-field" in c):
            cls = [c for c in div.get("class", []) if c.startswith("views-field-")]
            if not cls:
                continue
            key = cls[0].replace("views-field-field-", "").replace("views-field-", "")
            txt = clean_text(div.get_text(" ", strip=True))
            if key != "title" and txt:
                fields.setdefault(key, txt)

        text = clean_text(soup.get_text(" ", strip=True))
        tel = soup.find("a", href=re.compile(r"^tel:"))
        phone = clean_text(tel.get_text(" ")) if tel else fields.get("phone-number", "")

        site = ""
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href.startswith(("http://", "https://")) and "google.com/maps" not in href:
                site = href
                break

        address = fields.get("address", "") or fields.get("address-line", "")
        city, postcode = "", ""
        m = POSTCODE_UK.search(address or text)
        if m:
            postcode = m.group(0).upper()

        # UK 地址串格式：Address <街道...> <城市> <邮编> United Kingdom
        if address:
            prefix = address.replace("Address", "", 1).replace("United Kingdom", "")
            pm = POSTCODE_UK.search(prefix)
            if pm:
                tokens = prefix[:pm.start()].strip(" ,").split()
                street_suffix = re.compile(
                    r"(road|rd|street|st|lane|way|avenue|ave|close|drive|square|gardens|place|"
                    r"hill|park|estate|ind|industrial|retail|centre|center|row|walk|crescent|"
                    r"terrace|mews|quay|wharf|business|units?)", re.I)
                city = ""
                for tok in reversed(tokens):
                    if street_suffix.fullmatch(tok.strip(".,")):
                        continue
                    if re.fullmatch(r"\d+[a-zA-Z]?[-\d]*", tok):
                        continue
                    city = tok.strip(".,")
                    if city.lower() in {"keynes", "tyne", "sea", "trent", "regis", "bay", "thames", "upon"}:
                        # Staines-upon-Thames / Milton Keynes / Newcastle upon Tyne 这类复合地名
                        idx = tokens.index(tok)
                        parts = [city]
                        for prev in reversed(tokens[max(0, idx - 2):idx]):
                            p = prev.strip(".,")
                            if street_suffix.fullmatch(p) or re.search(
                                    r"(way|road|street|lane|avenue|drive|close|square|gardens|place|park|hill)$", p, re.I
                            ) or not (p[:1].isupper() or p.lower() in
                                      {"upon", "on", "en", "aan", "den", "der", "van", "ter", "le"}):
                                break
                            parts.insert(0, p)
                        city = clean_text(" ".join(parts))
                    break

        out.append({
            "country": "GB",
            "company": name,
            "city": city,
            "postcode": postcode,
            "address": address,
            "phone": phone,
            "email": pick_email(card, domain_of(site)),
            "website": site,
            "brands_carried": "invacare",
            "source": "dhcare_dealer_locator",
            "source_url": UK_URL,
            "raw_text": text[:300],
        })
    return out


# ---------------- UK 邮编 → 城市 ----------------

def resolve_uk_cities(recs: list[dict]) -> None:
    """用 postcodes.io 批量把邮编换成 post_town，避免从地址串里猜城市"""
    pcs = sorted({r["postcode"].replace(" ", "") for r in recs if r.get("postcode")})
    mapping: dict[str, str] = {}
    for i in range(0, len(pcs), 100):
        chunk = pcs[i:i + 100]
        try:
            resp = requests.post(
                "https://api.postcodes.io/postcodes",
                json={"postcodes": chunk}, headers=HEADERS, timeout=25,
            )
            if resp.status_code == 200:
                for item in resp.json().get("result", []):
                    q = (item.get("query") or "").replace(" ", "").upper()
                    d = item.get("result") or {}
                    town = (d.get("post_town") or "").strip()
                    # postcodes.io 现版本常只回 admin_district（如 Wiltshire/Spelthorne），
                    # 那是行政区不是邮镇，做邮件个性化没意义，宁可用地址串解析结果
                    if town and not re.search(r"(shire|county|borough|district|and\b)", town, re.I):
                        mapping[q] = town.title()
        except Exception:
            pass
        time.sleep(0.2)
    for r in recs:
        pc = r.get("postcode", "").replace(" ", "").upper()
        if mapping.get(pc):
            r["city"] = mapping[pc]


# ---------------- NL: Invacare 节点 ----------------

def fetch_nl_index() -> list[str]:
    r = get(NL_INDEX, timeout=45)
    if not r:
        return []
    m = re.search(r'data-drupal-selector="drupal-settings-json"[^>]*>(.*?)</script>', r.text, re.S)
    if not m:
        return []
    st = json.loads(m.group(1))
    return [str(x["mid"]) for x in st["dealerLocator"]["location"]]


def fetch_nl_node(mid: str) -> dict | None:
    url = f"https://www.invacare.nl/nl/node/{mid}"
    r = get(url, timeout=25, retries=2)
    if not r:
        return None
    soup = BeautifulSoup(r.text, "lxml")
    for t in soup(["script", "style", "nav", "footer", "header"]):
        t.decompose()
    body = soup.find("main") or soup.body
    text = clean_text(body.get_text(" ", strip=True)) if body else ""
    h1 = soup.find("h1")
    name = clean_text(h1.get_text(" ")) if h1 else ""
    if not name:
        title = soup.find("title")
        name = clean_text(title.get_text(" ")).split("|")[0] if title else ""
    if not name:
        return None

    tel = soup.find("a", href=re.compile(r"^tel:"))
    phone = clean_text(tel.get_text(" ")) if tel else ""
    site = ""
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith(("http://", "https://")) and not SOCIAL.search(href) and "invacare" not in href:
            site = href
            break

    email = pick_email(r.text, domain_of(site))
    pc = POSTCODE_NL.search(text)
    postcode = pc.group(0).upper().replace(" ", "") if pc else ""
    city = nl_city(text)

    return {
        "country": "NL", "company": name, "city": city, "postcode": postcode, "address": "",
        "phone": phone, "email": email, "website": site,
        "brands_carried": ";".join(sorted({b for b in BRAND_HINTS if b in text.lower()} | {"invacare"})) or "invacare",
        "source": "invacare_nl_dealerlocator", "source_url": url, "raw_text": text[:300],
    }


# ---------------- NL: Van Os 分省 ----------------

def vanos_domains() -> list[str]:
    doms = []
    for prov in VANOS_PROVINCES:
        r = get(f"https://www.vanosmedical.nl/en/dealers-in-{prov}", timeout=45)
        if not r:
            continue
        soup = BeautifulSoup(r.text, "lxml")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if not href.startswith(("http://", "https://")):
                continue
            if SOCIAL.search(href) or "vanosmedical" in href:
                continue
            d = domain_of(href)
            if d and d not in MANUFACTURER_DOMAINS:
                doms.append(d)
    return list(dict.fromkeys(doms))


def enrich_nl_site(d: str) -> dict | None:
    for scheme in ("https://", "http://"):
        r = get(scheme + d, timeout=20, retries=1)
        if not r:
            continue
        soup = BeautifulSoup(r.text, "lxml")
        for t in soup(["script", "style"]):
            t.decompose()
        text = clean_text(soup.get_text(" ", strip=True))

        if d in MANUFACTURER_DOMAINS or not MOBILITY_KW.search(text):
            return None

        name = ""
        og = soup.find("meta", property="og:site_name")
        if og and og.get("content"):
            name = clean_text(og["content"])
        if not name:
            t = soup.find("title")
            name = clean_text(t.get_text(" ")).split("|")[0].split(" - ")[0] if t else ""
        name = re.sub(r"^(Welkom bij|Welkom op|Home)\s+", "", name, flags=re.I)
        if not name or name.strip().lower() in {"home", "welkom", "contact", "website", "index"}:
            return None
        # 站点标题常带口号或栏目，收敛成公司名
        name = re.split(r"\s+[|l]\s+|\s+[–-]\s+", name)[0].strip()
        name = re.sub(r"\s+(website|site|home|welkom|online)$", "", name, flags=re.I).strip()
        if (
            len(name) > 42
            or len(name.split()) > 4
            or name[:1].islower()
            or re.search(r"\bvoor iedereen\b|\buw partner\b", name, re.I)
            or re.match(r"^(Al |Uw |Welkom|Zorgwinkel voor|Wij |Bij |De thuiszorgwinkel voor)", name, re.I)
        ):
            name = re.sub(r"^www\.", "", d).split(".")[0].replace("-", " ").title()

        if not RETAIL_KW.search(text):
            return None

        tel = soup.find("a", href=re.compile(r"^tel:"))
        phone = clean_text(tel.get_text(" ")) if tel else ""
        if not phone:
            pm = PHONE_NL.search(text)
            phone = clean_text(pm.group(1)) if pm else ""
        email = pick_email(r.text, d)

        pc = POSTCODE_NL.search(text)
        postcode = pc.group(0).upper().replace(" ", "") if pc else ""
        city = nl_city(text)

        if not name:
            return None
        return {
            "country": "NL", "company": name, "city": city, "postcode": postcode, "address": "",
            "phone": phone, "email": email, "website": scheme + d,
            "brands_carried": ";".join(sorted({b for b in BRAND_HINTS if b in text.lower()} | {"van os"})),
            "source": "vanos_dealer_pages", "source_url": f"https://www.vanosmedical.nl/en/dealers",
            "raw_text": text[:300],
        }
    return None


# ---------------- NL: DHG ----------------

def fetch_dhg() -> list[dict]:
    r = get(NL_DHG, timeout=45)
    if not r:
        return []
    soup = BeautifulSoup(r.text, "lxml")
    for t in soup(["script", "style"]):
        t.decompose()
    lines = [clean_text(x) for x in soup.get_text("\n").split("\n")]
    lines = [x for x in lines if x]

    out = []
    buf = []
    for line in lines:
        buf.append(line)
        if len(buf) > 6:
            buf.pop(0)
        if EMAIL_RE.fullmatch(line.strip()):
            email = line.strip().lower()
            if email.endswith(tuple("." + d for d in VENDOR_DOMAINS)):
                buf = []
                continue
            addr = next((x for x in reversed(buf[:-1]) if POSTCODE_NL.search(x)), "")
            phone = ""
            for x in reversed(buf[:-1]):
                pm = PHONE_NL.search(x)
                if pm:
                    phone = clean_text(pm.group(1))
                    break
                if re.fullmatch(r"[0-9\-\s()]{9,20}", x):
                    phone = x.strip()
                    break
            name = ""
            if addr:
                idx = buf.index(addr)
                if idx > 0:
                    name = buf[idx - 1]
            if not name:
                name = buf[-3] if len(buf) >= 3 else ""
            name = re.sub(r"^(T:?|Tel\.?)\s*", "", name, flags=re.I)
            if not name or not re.search(r"[A-Za-zÀ-ÿ]{3,}", name):
                buf = []
                continue
            pc = POSTCODE_NL.search(addr)
            postcode = pc.group(0).upper().replace(" ", "") if pc else ""
            city = nl_city(addr)
            out.append({
                "country": "NL", "company": name, "city": city, "postcode": postcode,
                "address": addr, "phone": phone, "email": email, "website": "",
                "brands_carried": "dhg;linido",
                "source": "dhg_nl_dealers", "source_url": NL_DHG, "raw_text": " | ".join(buf[-3:]),
            })
            buf = []
    return out


# ---------------- 合并与打分 ----------------

def completeness(r: dict) -> int:
    return sum(1 for k in ("company", "city", "phone", "email", "website") if r.get(k))


def grade(r: dict) -> tuple[int, str]:
    s = 50  # 品类匹配 40 + 渠道类型 10（经销商定位页本身已证明卖移动辅具）
    s += 10 if r.get("website") else 0
    s += 10 if r.get("email") else 0
    s += 10 if r.get("phone") else 0
    s += 5 if r.get("city") else 0
    s += 5 if r.get("postcode") else 0
    s += min(10, completeness(r) * 2)
    if r.get("email") and r.get("phone") and r.get("website"):
        return min(100, s), "A"
    if r.get("email") and (r.get("phone") or r.get("website")):
        return min(100, s), "B"
    return min(100, s), "C"


def merge(records: list[dict]) -> list[dict]:
    by_key: dict[str, dict] = {}
    for r in records:
        if not r.get("company"):
            continue
        keys = []
        n = norm_name(r["company"])
        if n:
            keys.append("name:" + n)
        d = domain_of(r.get("website", ""))
        md = r.get("email", "").split("@")[-1] if r.get("email") else ""
        if d and d not in MANUFACTURER_DOMAINS:
            keys.append("dom:" + d)
        if md and md not in GENERIC_MAIL:
            keys.append("mail:" + md)

        hit = None
        for k in keys:
            if k in by_key:
                hit = by_key[k]
                break
        if hit:
            for f in ("phone", "email", "website", "city", "postcode", "address", "brands_carried"):
                if not hit.get(f) and r.get(f):
                    hit[f] = r[f]
            if r.get("brands_carried"):
                merged = set(filter(None, (hit.get("brands_carried", "") + ";" + r["brands_carried"]).split(";")))
                hit["brands_carried"] = ";".join(sorted(merged))
            continue
        by_key[keys[0]] = r
        for k in keys[1:]:
            by_key.setdefault(k, r)
    # 去重后返回唯一对象
    uniq = list({id(v): v for v in by_key.values()}.values())

    # 二次去重：同一邮箱域 / 同一官网域只保留字段最全的一条
    seen, out = set(), []
    for r in sorted(uniq, key=lambda x: -completeness(x)):
        d = domain_of(r.get("website", ""))
        md = r.get("email", "").split("@")[-1] if r.get("email") else ""
        key = d or md
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(r)
    return out


def main():
    log = {}

    uk = fetch_uk()
    log["uk_raw"] = len(uk)
    resolve_uk_cities(uk)
    uk = merge(uk)
    log["uk_unique"] = len(uk)

    mids = fetch_nl_index()
    nl_nodes = []
    if mids:
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(fetch_nl_node, m) for m in mids]
            for f in as_completed(futs):
                r = f.result()
                if r:
                    nl_nodes.append(r)
    log["nl_invacare_nodes"] = len(nl_nodes)

    doms = vanos_domains()
    log["vanos_domains"] = len(doms)
    nl_vanos = []
    if doms:
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(enrich_nl_site, d) for d in doms]
            for f in as_completed(futs):
                r = f.result()
                if r:
                    nl_vanos.append(r)
    log["nl_vanos_sites"] = len(nl_vanos)

    nl_dhg = fetch_dhg()
    log["nl_dhg_rows"] = len(nl_dhg)

    nl_all = merge(nl_nodes + nl_vanos + nl_dhg)
    log["nl_unique"] = len(nl_all)

    for r in uk + nl_all:
        r["icp_score"], r["tier"] = grade(r)

    uk.sort(key=lambda x: (-x["icp_score"], -completeness(x)))
    nl_all.sort(key=lambda x: (-x["icp_score"], -completeness(x)))

    picked_uk = uk[:120]
    picked_nl = nl_all[:80]
    log["picked_uk"] = len(picked_uk)
    log["picked_nl"] = len(picked_nl)

    rows = picked_uk + picked_nl
    for i, r in enumerate(rows, 1):
        r["id"] = f"L{i:03d}"
        r["segment"] = "dealer"
        r["contact_role"] = "purchasing"
        r.setdefault("brands_carried", "")
        local = r.get("email", "").split("@")[0]
        r["email_type"] = ("corp_generic" if local in
                           {"info", "sales", "verkoop", "contact", "hello", "hallo", "office", "service", "mail"}
                           else "corp_named") if r.get("email") else "none"
        r["status"] = "reachable" if r["tier"] in {"A", "B"} else "watch"
        r["notes"] = ""

        # 最后一道清洗：厂商/平台自身邮箱一律不留
        dom = r.get("email", "").split("@")[-1]
        if dom and (dom in VENDOR_DOMAINS or dom in MANUFACTURER_DOMAINS):
            r["email"] = ""
            r["email_type"] = "none"

        # 名称首字母小写多半是截断残片，改用官网/邮箱域名还原
        if r.get("company")[:1].islower():
            d = domain_of(r.get("website", "")) or r.get("email", "").split("@")[-1]
            if d:
                r["company"] = re.sub(r"^www\.", "", d).split(".")[0].replace("-", " ").replace("_", " ").title()

    cols = ["id", "country", "company", "city", "postcode", "segment", "contact_role",
            "email", "email_type", "phone", "website", "brands_carried", "icp_score", "tier",
            "status", "source", "source_url", "notes"]
    with open(CLEAN / "leads_uk_nl_200.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook()
        ws = wb.active
        ws.title = "leads_200"
        ws.append(cols)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([r.get(c, "") for c in cols])
        widths = {"company": 40, "email": 34, "website": 38, "source_url": 54, "brands_carried": 26}
        for idx, c in enumerate(cols, 1):
            col = ws.cell(row=1, column=idx).column_letter
            ws.column_dimensions[col].width = widths.get(c, 13)
        ws.freeze_panes = "A2"
        wb.save(CLEAN / "leads_uk_nl_200.xlsx")
        log["xlsx"] = "ok"
    except Exception as e:
        log["xlsx"] = f"failed: {e}"

    (RAW / "dealers_uk_raw.json").write_text(json.dumps(uk, ensure_ascii=False, indent=2), encoding="utf-8")
    (RAW / "dealers_nl_raw.json").write_text(json.dumps(nl_all, ensure_ascii=False, indent=2), encoding="utf-8")

    stats = {
        "total": len(rows),
        "GB": sum(1 for r in rows if r["country"] == "GB"),
        "NL": sum(1 for r in rows if r["country"] == "NL"),
        "with_email": sum(1 for r in rows if r.get("email")),
        "with_phone": sum(1 for r in rows if r.get("phone")),
        "with_website": sum(1 for r in rows if r.get("website")),
        "tier_A": sum(1 for r in rows if r["tier"] == "A"),
        "tier_B": sum(1 for r in rows if r["tier"] == "B"),
        "tier_C": sum(1 for r in rows if r["tier"] == "C"),
        "email_rate": round(sum(1 for r in rows if r.get("email")) / max(1, len(rows)) * 100, 1),
        "sources": {s: sum(1 for r in rows if r["source"] == s) for s in {r["source"] for r in rows}},
    }
    log["stats"] = stats
    (CLEAN / "collect_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(log, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
