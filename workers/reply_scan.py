"""扫描收件箱里的回复：自动识别退订、自动回复和真回复。

用法：
  python workers\reply_scan.py [--days 7] [--dry-run]

只处理与本系统外发相关的邮件（发件地址出现在 send_state.json 的 sent / followups / followups2），
分三类：
  opt_out   正文含 stop / unsubscribe / afmelden / afzeggen / verwijder / opt out → 写入 send_state.json 的 opt_out
  auto_reply 自动回复（Auto-Submitted、Out of Office、Vacation、Holiday Hours、Automatisch antwoord 等）→ 只记状态
  reply     其余 → 进 data\clean\replies.json 并标 needs_human，同时打印到日志

幂等：以 Message-ID 做 seen 集合，已处理过的不再处理。
产出：data\clean\replies.json（items + seen），发送状态的 opt_out / auto_replies。
"""

from __future__ import annotations

import argparse
import email
import imaplib
import json
import re
import sys
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

from read_bounces import auth, dec, html2text, text_of

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
STATE = CLEAN / "send_state.json"
REPLIES = CLEAN / "replies.json"

REPLY_PREFIX = re.compile(r"^\s*(re|aw|antw|antwoord|回复|答复|sv)\s*[:：]", re.I)

OPT_OUT_WORDS = [
    "stop", "unsubscribe", "opt out", "opt-out", "optout",
    "afmelden", "afzeggen", "verwijder", "verwijderen", "verwijderd",
    "remove me", "take me off", "no more mail", "no more email",
]
OPT_OUT_RE = re.compile(r"\b(" + "|".join(re.escape(w) for w in OPT_OUT_WORDS) + r")\b", re.I)

AUTO_SUBJECT = ("out of office", "auto-reply", "auto reply", "automatic reply", "autoreply",
                "auto response", "automatic response", "vacation", "holiday hours", "on leave",
                "automatisch antwoord", "afwezig", "niet aanwezig", "abwesenheit")
AUTO_BODY = ("out of the office", "currently out of", "i am out of the office", "on annual leave",
             "automatisch antwoord", "afwezig van", "tijdelijk niet bereikbaar", "abwesenheitsnotiz")

QUOTE_MARKERS = [
    re.compile(r"^-{2,}\s*(original message|oorspronkelijk bericht|forwarded message|doorgestuurd)", re.I),
    re.compile(r"^on .+ wrote:\s*$", re.I),
    re.compile(r"^op .+ schreef .+:\s*$", re.I),
    re.compile(r"^_{8,}\s*$"),
    re.compile(r"^(van|from)\s*:\s*.+", re.I),
]


def is_reply_subject(subj: str) -> bool:
    """Re: 前缀，或 "Out of Office Re: / Holiday Hours Re:" 这类带自动回复前缀的主题。"""
    if REPLY_PREFIX.match(subj or ""):
        return True
    low = (subj or "").lower()
    return "re:" in low or any(k in low for k in AUTO_SUBJECT)


def addr_of(s: str) -> str:
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", s or "")
    return m.group(0).lower() if m else ""


def trim_quoted(text: str) -> str:
    """去掉引用原文和自己的页脚，只留对方新写的内容。"""
    out = []
    for line in (text or "").splitlines():
        if any(p.match(line.strip()) for p in QUOTE_MARKERS):
            break
        if line.lstrip().startswith(">"):
            continue
        if "Reply \"stop\" and we remove you from our list" in line:
            continue
        if "Antwoord \"stop\" en wij verwijderen u van de lijst" in line:
            continue
        out.append(line)
    return "\n".join(out).strip()


def load_json(p: Path, default: dict) -> dict:
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return default


def save_json(p: Path, obj: dict) -> None:
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def mail_date_iso(msg) -> str:
    try:
        d = parsedate_to_datetime(msg.get("Date"))
        return d.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
    except Exception:
        return datetime.now().isoformat(timespec="seconds")


def is_auto_reply(msg, subject: str, body: str) -> bool:
    auto_sub = (msg.get("Auto-Submitted") or "").strip().lower()
    if auto_sub and auto_sub != "no":
        return True
    if msg.get("X-Auto-Response-Suppress") or msg.get("X-Autorespond") or msg.get("X-Autoreply"):
        return True
    if (msg.get("Precedence") or "").strip().lower() in ("auto_reply", "junk", "bulk"):
        return True
    sl, bl = subject.lower(), body.lower()
    if any(k in sl for k in AUTO_SUBJECT):
        return True
    return any(k in bl for k in AUTO_BODY)


def classify(msg, subject: str, body: str) -> str:
    if is_auto_reply(msg, subject, body):
        return "auto_reply"
    clean = trim_quoted(body)
    if OPT_OUT_RE.search(clean):
        return "opt_out"
    return "reply"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true", help="只打印识别结果，不写任何文件")
    args = ap.parse_args()

    st = load_json(STATE, {"sent": {}, "failed": {}, "days": {}})
    rep = load_json(REPLIES, {"seen": {}, "items": []})
    seen: dict = rep.setdefault("seen", {})
    items: list = rep.setdefault("items", [])

    # 地址 → (group_id, 阶段)
    index: dict[str, tuple[str, str]] = {}
    for stage, key in (("followup2", "followups2"), ("followup", "followups"), ("sent", "sent")):
        for gid, s in st.get(key, {}).items():
            if s.get("email"):
                index[s["email"].lower()] = (gid, stage)

    host, user, code, port, use_ssl = auth()
    own = user.lower()
    box = imaplib.IMAP4_SSL(host, port) if use_ssl else imaplib.IMAP4(host, port)
    box.login(user, code)
    box.select("INBOX")

    since = (date.today() - timedelta(days=args.days)).strftime("%d-%b-%Y")
    typ, data = box.search(None, f'(SINCE {since})')
    ids = data[0].split()
    print("收件箱近", args.days, "天邮件数:", len(ids))

    stats = {"opt_out": 0, "auto_reply": 0, "reply": 0, "skipped_seen": 0, "ignored": 0}
    new_items = []

    for i in ids:
        typ, raw = box.fetch(i, "(RFC822)")
        if typ != "OK" or not raw or not raw[0]:
            continue
        try:
            msg = email.message_from_bytes(raw[0][1])
        except Exception:
            continue
        frm = dec(msg.get("From"))
        frm_addr = addr_of(frm)
        subj = dec(msg.get("Subject"))
        if not frm_addr or frm_addr == own:
            continue
        hit = index.get(frm_addr)
        if not hit:
            stats["ignored"] += 1
            continue
        if not is_reply_subject(subj):
            stats["ignored"] += 1
            continue

        mid = (msg.get("Message-ID") or "").strip()
        if not mid:
            mid = f"<noid-{frm_addr}-{mail_date_iso(msg)}>"
        if mid in seen:
            stats["skipped_seen"] += 1
            continue

        gid, stage = hit
        body = text_of(msg)
        if "<html" in body.lower():
            body = html2text(body)
        cls = classify(msg, subj, body)
        at = mail_date_iso(msg)
        snippet = re.sub(r"\s+", " ", trim_quoted(body))[:300]
        item = {
            "mid": mid, "date": dec(msg.get("Date")), "from": frm, "email": frm_addr,
            "subject": subj, "group_id": gid, "stage": stage, "class": cls,
            "needs_human": cls == "reply", "snippet": snippet,
            "handled_at": datetime.now().isoformat(timespec="seconds"),
            "action": "",
        }

        if cls == "opt_out":
            if gid in st.get("opt_out", {}):
                item["action"] = "opt_out already on file"
            else:
                item["action"] = "opt_out written"
                if not args.dry_run:
                    st.setdefault("opt_out", {})[gid] = {
                        "email": frm_addr, "at": at, "reason": "replied stop",
                        "reply_mid": mid, "source": "reply_scan"}
        elif cls == "auto_reply":
            item["action"] = "auto_reply recorded"
            if not args.dry_run:
                st.setdefault("auto_replies", {})[gid] = {
                    "email": frm_addr, "at": at, "subject": subj, "mid": mid}
        else:
            item["action"] = "needs human"
            print(f"[NEEDS HUMAN] {gid} {frm_addr} | {subj}\n    {snippet[:200]}")

        stats[cls] += 1
        new_items.append(item)
        seen[mid] = {"at": item["handled_at"], "class": cls, "group_id": gid}

    box.logout()

    if not args.dry_run and new_items:
        items.extend(new_items)
        rep["updated_at"] = datetime.now().isoformat(timespec="seconds")
        save_json(REPLIES, rep)
        save_json(STATE, st)
        written = [i["group_id"] for i in new_items if i["action"] == "opt_out written"]
        if written:
            print("opt_out 已写入:", written)

    print("新回复分类:", json.dumps(stats, ensure_ascii=False))
    print("opt_out 累计:", len(st.get("opt_out", {})), sorted(st.get("opt_out", {}).keys()))
    for it in new_items:
        print(f"  [{it['class']}] {it['group_id']} {it['email']} | {it['subject'][:70]}")

    if args.dry_run:
        print("（dry-run，未写入任何文件）")


if __name__ == "__main__":
    sys.exit(main())
