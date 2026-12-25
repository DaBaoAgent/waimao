"""从 QQ 邮箱 IMAP 读取退信，解析被退回的收件人与原因。

用法：python workers\read_bounces.py [--days 7]
产出：data\clean\bounces.json、控制台汇总
"""

import argparse
import email
import imaplib
import json
import re
from datetime import date, timedelta
from email.header import decode_header, make_header
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"


def auth() -> tuple[str, str, str, int, bool]:
    """返回 (imap_host, user, password, port, use_ssl)，取自 config 的 imap 段（缺省回退 QQ）。"""
    cfg = json.load(open(ROOT / "config" / "outreach.json", encoding="utf-8"))
    im = cfg.get("imap") or {}
    host = im.get("host", "imap.qq.com")
    user = im.get("user", cfg["smtp"]["user"])
    port = int(im.get("port", 993))
    use_ssl = bool(im.get("ssl", True))
    pf = Path(im.get("pass_file") or cfg["smtp"]["pass_file"])
    text = pf.read_text(encoding="utf-8", errors="ignore")
    code = re.search(r"(?:授权码|密码|password)\s*[：:]\s*(\S+)", text, re.I).group(1)
    return host, user, code, port, use_ssl


def dec(s: str) -> str:
    if not s:
        return ""
    try:
        out = []
        for part, cs in decode_header(s):
            if isinstance(part, bytes):
                for enc in ([cs] if isinstance(cs, str) else []) + ["utf-8", "gb18030"]:
                    try:
                        out.append(part.decode(enc, "strict"))
                        break
                    except Exception:
                        continue
                else:
                    out.append(part.decode("gb18030", "ignore"))
            else:
                out.append(part)
        return "".join(out)
    except Exception:
        return s


def html2text(html: str) -> str:
    import html as h
    txt = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.I | re.S)
    txt = re.sub(r"<br\s*/?>|</p>|</tr>|</td>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"[ \t]+", " ", h.unescape(txt))


def text_of(msg) -> str:
    parts = []
    for p in msg.walk():
        if p.get_content_type() in ("text/plain", "text/html", "message/delivery-status", "message/rfc822"):
            try:
                payload = p.get_payload(decode=True)
                if payload:
                    charset = p.get_content_charset() or "utf-8"
                    for cs in (charset, "gb18030", "utf-8"):
                        try:
                            parts.append(payload.decode(cs, "strict"))
                            break
                        except Exception:
                            continue
                    else:
                        parts.append(payload.decode("utf-8", "ignore"))
                elif isinstance(p.get_payload(), str):
                    parts.append(p.get_payload())
            except Exception:
                pass
    return "\n".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args()

    host, user, code, port, use_ssl = auth()
    box = imaplib.IMAP4_SSL(host, port) if use_ssl else imaplib.IMAP4(host, port)
    box.login(user, code)
    box.select("INBOX")

    since = (date.today() - timedelta(days=args.days)).strftime("%d-%b-%Y")
    typ, data = box.search(None, f'(SINCE {since})')
    ids = data[0].split()
    print("收件箱近", args.days, "天邮件数:", len(ids))

    bounces = []
    for i in ids:
        typ, raw = box.fetch(i, "(RFC822)")
        if typ != "OK" or not raw or not raw[0]:
            continue
        msg = email.message_from_bytes(raw[0][1])
        subj = dec(msg.get("Subject"))
        frm = dec(msg.get("From"))
        body = text_of(msg)
        is_bounce = any(k in subj.lower() for k in ("退信", "undeliver", "delivery status", "returned",
                                                    "failure", "无法投递", "退回", "message blocked"))
        is_post = ("mailer-daemon" in frm.lower()) or (
            "postmaster" in frm.lower() and any(k in subj.lower() for k in ("退信", "undeliver", "无法投递", "退回")))
        if not (is_bounce or is_post):
            continue

        m_rcpt = re.search(r"(?:Final-Recipient|Original-Recipient):\s*rfc822;\s*([^\s;]+)", body, re.I)
        if not m_rcpt:
            m_rcpt = re.search(r"(?:您的邮件已成功发送到|无法发送到|your message to|message to)\s*<?([\w.+-]+@[\w.-]+)>?", body, re.I)
        if not m_rcpt:
            m_rcpt = re.search(r"([\w.+-]+@[\w-]+\.[\w.-]+)", body)
        m_subj = re.search(r"(?:被退回邮件主题|Original Subject|主题)[:：]\s*(.+)", body)
        m_code = re.search(r"(?:Status|Diagnostic-Code|诊断信息)[:：]\s*(.+)", body, re.I)
        m_550 = re.search(r"\b(5\d\d[ -][0-9.]+[^\n]{0,120})", body)
        body_txt = html2text(body)
        m_reason = re.search(r"(?:原因|Reason)[:：]\s*([^\n]{0,160})", body_txt)
        m_reason = re.search(r"退信原因\s*(.+?)(?:建议|----------|如果您|$)", body_txt, re.S)
        bounces.append({
            "date": dec(msg.get("Date")),
            "from": frm,
            "subject": subj,
            "rcpt": (m_rcpt.group(1) if m_rcpt else "").strip("<> "),
            "orig_subject": (m_subj.group(1).strip() if m_subj else ""),
            "diag": (m_code.group(1).strip() if m_code else (m_550.group(1).strip() if m_550 else "")),
            "reason": re.sub(r"\s+", " ", m_reason.group(1)).strip()[:220] if m_reason else "",
            "snippet": re.sub(r"\s+", " ", body_txt)[:500],
        })

    out = CLEAN / "bounces.json"
    old = {"items": []}
    if out.exists():
        try:
            old = json.loads(out.read_text(encoding="utf-8"))
        except Exception:
            pass
    # 与历史退信合并，避免每次拉取把旧记录覆盖掉
    merged = list(old.get("items", []))
    seen = {(i.get("rcpt", "").lower(), (i.get("date") or "")[:16]) for i in merged}
    for b in bounces:
        key = (b.get("rcpt", "").lower(), (b.get("date") or "")[:16])
        if key not in seen:
            merged.append(b)
            seen.add(key)
    out.write_text(json.dumps({"count": len(merged), "items": merged}, ensure_ascii=False, indent=1),
                   encoding="utf-8")

    print("本次新退信:", len(bounces), "｜累计:", len(merged))
    codes = {}
    rcpts = []
    for b in bounces:
        c = (b["diag"][:60] or "?")
        codes[c] = codes.get(c, 0) + 1
        if b["rcpt"]:
            rcpts.append(b["rcpt"].lower())
    for c, n in sorted(codes.items(), key=lambda x: -x[1])[:12]:
        print(f"  {n:>3}  {c}")
    print("被退收件人（去重）:", len(set(rcpts)))
    for r in sorted(set(rcpts))[:30]:
        print("   -", r)


if __name__ == "__main__":
    main()
