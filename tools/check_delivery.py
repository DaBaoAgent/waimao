"""检查企业邮箱收件箱最近信件与 SPF/DKIM/DMARC 认证结果。

用法：python tools\check_delivery.py [--n 5] [--box INBOX]
"""

import argparse
import email
import imaplib
import json
import re
from email.header import decode_header
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFG = json.load(open(ROOT / "config" / "outreach.json", encoding="utf-8"))
IMAP = CFG.get("imap") or {}


def pwd() -> str:
    text = Path(IMAP["pass_file"]).read_text(encoding="utf-8", errors="ignore")
    return re.search(r"(?:授权码|密码|password)\s*[：:]\s*(\S+)", text, re.I).group(1)


def dec(s: str) -> str:
    try:
        out = []
        for part, cs in decode_header(s or ""):
            if isinstance(part, bytes):
                for enc in ([cs] if isinstance(cs, str) else []) + ["utf-8", "gb18030"]:
                    try:
                        out.append(part.decode(enc))
                        break
                    except Exception:
                        continue
                else:
                    out.append(part.decode("utf-8", "ignore"))
            else:
                out.append(part)
        return "".join(out)
    except Exception:
        return s or ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    args = ap.parse_args()

    box = imaplib.IMAP4(IMAP["host"], IMAP["port"])
    box.login(IMAP["user"], pwd())
    typ, folders = box.list()
    print("文件夹:", [f.decode("utf-8", "ignore").split('"')[-2] for f in folders][:12])
    for folder in ["INBOX", "INBOX.Spam", "INBOX.Junk", "Junk", "Spam"]:
        try:
            typ, _ = box.select(folder)
        except Exception as e:
            print("skip", folder, e)
            continue
        if typ != "OK":
            continue
        typ, cnt = box.search(None, "ALL")
        ids = cnt[0].split()[-args.n:]
        print(f"\n=== {folder} 共 {len(cnt[0].split())} 封，取最近 {len(ids)} 封 ===")
        for i in ids:
            typ, raw = box.fetch(i, "(RFC822)")
            msg = email.message_from_bytes(raw[0][1])
            print("-" * 60)
            print("From:", dec(msg.get("From")))
            print("To:", dec(msg.get("To")))
            print("Subject:", dec(msg.get("Subject")))
            print("Date:", msg.get("Date"))
            for h in ("Authentication-Results", "Received-SPF", "DKIM-Signature", "X-Spam", "X-Spam-Status"):
                v = msg.get(h)
                if v:
                    print(f"{h}:", re.sub(r"\s+", " ", v)[:220])
    box.logout()


if __name__ == "__main__":
    main()
