"""邮箱可送达性预检：MX 解析 + SMTP RCPT 探测（不发信），并识别 catch-all 域。

可独立运行：
    python workers\email_verify.py --emails a@b.com,c@d.com
    python workers\email_verify.py --queue            # 校验发送队列全部邮箱
结果写入 data\clean\email_verify.json
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import smtplib
import string
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import dns.resolver

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
STATE = CLEAN / "email_verify.json"

SENDER = "1361098634@qq.com"
TIMEOUT = 8

_lock = threading.Lock()
_cache_mx: dict[str, list[str]] = {}
_cache_catchall: dict[str, bool | None] = {}


def mx_hosts(domain: str) -> list[str]:
    if domain in _cache_mx:
        return _cache_mx[domain]
    hosts: list[str] = []
    try:
        ans = dns.resolver.resolve(domain, "MX", lifetime=8)
        hosts = [str(r.exchange).rstrip(".") for r in sorted(ans, key=lambda r: r.preference)]
    except Exception:
        hosts = [domain]
    _cache_mx[domain] = hosts
    return hosts


def _rcpt(host: str, email_addr: str) -> tuple[int, str]:
    last_exc = None
    for attempt in range(1):
        s = smtplib.SMTP(local_hostname="smtp.qq.com", timeout=TIMEOUT)
        try:
            s.connect(host, 25)
            s.ehlo_or_helo_if_needed()
            s.mail(SENDER)
            code, msg = s.rcpt(email_addr)
            return code, msg.decode("utf-8", "ignore") if isinstance(msg, bytes) else str(msg)
        except Exception as e:
            last_exc = e
            time.sleep(1.0 + attempt)
        finally:
            try:
                s.quit()
            except Exception:
                try:
                    s.close()
                except Exception:
                    pass
    raise last_exc  # type: ignore[misc]


def catchall(domain: str) -> bool | None:
    if domain in _cache_catchall:
        return _cache_catchall[domain]
    rnd = "".join(random.choice(string.ascii_lowercase) for _ in range(12)) + "@" + domain
    res = None
    for host in mx_hosts(domain)[:2]:
        try:
            code, _ = _rcpt(host, rnd)
            if code in (250, 251):
                res = True
            elif code in (550, 551, 553, 501):
                res = False
            break
        except Exception:
            continue
    _cache_catchall[domain] = res
    return res


def probe(email_addr: str) -> dict:
    email_addr = (email_addr or "").strip().lower()
    if "@" not in email_addr:
        return {"email": email_addr, "status": "invalid_syntax", "code": ""}
    domain = email_addr.split("@")[1]
    hosts = mx_hosts(domain)
    last = ""
    for host in hosts[:2]:
        try:
            code, msg = _rcpt(host, email_addr)
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
            continue
        if code in (250, 251):
            ca = catchall(domain)
            return {"email": email_addr, "status": "catch_all" if ca else "ok",
                    "code": f"{code}", "mx": host, "msg": msg[:120]}
        if code in (550, 551, 553, 501):
            low = msg.lower()
            if "invalid helo" in low or "helo name" in low or "access denied" in low:
                last = f"probe_blocked: {code} {msg[:100]}"
                continue
            return {"email": email_addr, "status": "user_unknown", "code": str(code),
                    "mx": host, "msg": msg[:160]}
        if 400 <= code < 500:
            return {"email": email_addr, "status": "deferred", "code": str(code),
                    "mx": host, "msg": msg[:120]}
        last = f"{code} {msg[:120]}"
    return {"email": email_addr, "status": "unreachable", "code": "", "msg": last[:160]}


def load_results() -> dict:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_results(res: dict) -> None:
    STATE.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


def verify_many(emails: list[str], workers: int = 8) -> dict:
    emails = [e.strip().lower() for e in dict.fromkeys(emails) if e and "@" in e]
    res = load_results()
    todo = [e for e in emails if e not in res or res[e].get("status") in ("unreachable", "deferred", "retry")]
    print(f"待校验 {len(todo)} / 共 {len(emails)}（已有缓存 {len(emails)-len(todo)}）")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(probe, e): e for e in todo}
        for i, f in enumerate(as_completed(futs), 1):
            e = futs[f]
            try:
                r = f.result()
            except Exception as exc:
                r = {"email": e, "status": "unreachable", "msg": str(exc)[:120]}
            with _lock:
                res[e] = r
            if i % 10 == 0 or i == len(todo):
                print(f"  {i}/{len(todo)} ... {e} -> {r['status']}", flush=True)
    save_results(res)
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--emails", default="")
    ap.add_argument("--queue", action="store_true")
    ap.add_argument("--file", default="")
    args = ap.parse_args()

    emails: list[str] = []
    if args.emails:
        emails += [e.strip() for e in args.emails.split(",")]
    if args.queue:
        p = CLEAN / "send_queue_round1.csv"
        rows = list(csv.DictReader(open(p, encoding="utf-8-sig")))
        emails += [r["email"] for r in rows if r.get("email")]
    if args.file:
        emails += [l.strip() for l in Path(args.file).read_text(encoding="utf-8").splitlines()]

    res = verify_many(emails)
    stat: dict[str, int] = {}
    for e in emails:
        s = res.get(e, {}).get("status", "?")
        stat[s] = stat.get(s, 0) + 1
    print("结果分布:", stat)


if __name__ == "__main__":
    main()
