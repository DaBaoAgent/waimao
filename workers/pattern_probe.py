"""按常见角色前缀枚举域名邮箱并要求 MX 端 250，用来替换已退信的通用地址。

用法：python workers\pattern_probe.py --domains remtec-uk.com,oakhammobility.co.uk
      python workers\pattern_probe.py --bounced        # 处理退信涉及的域名
输出：data\clean\pattern_candidates.json
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from email_verify import catchall, mx_hosts, probe  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
OUT = CLEAN / "pattern_candidates.json"

GB = ["info", "sales", "enquiries", "office", "hello", "admin", "contact", "accounts",
      "service", "shop", "orders", "reception", "mail", "team", "websales"]
NL = ["info", "verkoop", "klantenservice", "contact", "service", "bestelling", "administratie",
      "orders", "winkel", "hallo", "sales"]


def patterns(domain: str, country: str) -> list[str]:
    locs = NL if country == "NL" else GB
    # 域名自带的地名/品牌前缀也试一次，例如 oakhammobility.co.uk -> oakham@
    stem = domain.split(".")[0]
    extra = [stem] if len(stem) > 3 else []
    return [f"{l}@{domain}" for l in dict.fromkeys(locs + extra)]


def scan(domain: str, country: str) -> dict:
    if not mx_hosts(domain):
        return {"domain": domain, "status": "no_mx", "hits": []}
    ca = catchall(domain)
    if ca:
        return {"domain": domain, "status": "catchall", "hits": []}
    hits = []
    for e in patterns(domain, country):
        r = probe(e)
        if r["status"] in ("ok", "catch_all"):
            hits.append({"email": e, "status": r["status"]})
        if len(hits) >= 3:
            break
    return {"domain": domain, "status": "scanned", "hits": hits}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--domains", default="")
    ap.add_argument("--bounced", action="store_true")
    ap.add_argument("--country", default="GB")
    args = ap.parse_args()

    pairs: list[tuple[str, str]] = []
    if args.bounced:
        b = json.loads((CLEAN / "bounces.json").read_text(encoding="utf-8"))
        import csv
        rows = list(csv.DictReader(open(CLEAN / "send_queue_round1.csv", encoding="utf-8-sig")))
        addr2country = {r["email"].lower(): r["country"] for r in rows if r.get("email")}
        for rcpt in {i["rcpt"].lower() for i in b["items"] if i.get("rcpt")}:
            if "@" in rcpt:
                pairs.append((rcpt.split("@")[1], addr2country.get(rcpt, args.country)))
    for d in [x for x in args.domains.split(",") if x.strip()]:
        pairs.append((d.strip(), args.country))
    pairs = list(dict.fromkeys(pairs))
    print(f"扫描 {len(pairs)} 个域名")

    with ThreadPoolExecutor(max_workers=5) as ex:
        res = list(ex.map(lambda p: scan(*p), pairs))
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    ok = sum(1 for r in res if r["hits"])
    print(f"命中 {ok}/{len(res)} 个域名")
    for r in res:
        print(f"  {r['status']:9} {r['domain']:32} {', '.join(h['email'] for h in r['hits']) or '-'}")


if __name__ == "__main__":
    main()
