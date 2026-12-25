# 发信通道：切到 unqcare.com 企业邮箱

2026-12-08 起，waimao 项目对外发信从 QQ 免费邮箱切到佳康顺自有域名企业邮箱。

## 一、账号与服务器

| 项 | 值 |
|---|---|
| 发信地址 | `xiang.chen@unqcare.com` |
| 显示名 | `XiangGo Cheng \| Jiakangshun` |
| 发送服务器 | `s406k.chinaemail.cn`，SMTP **465 / SSL**（实测登录通过） |
| 接收服务器 | `p406k.chinaemail.cn`，IMAP **143**（实测登录通过）；993 SSL 握手失败，暂不用 |
| 凭据文件 | `D:\BaiduSyncdisk\2 @AI编程\账号\佳康顺邮箱.txt`（含密码，勿入库） |
| 域名归属 | unqcare.com＝昆山佳康顺医疗器械有限公司官网域 |

## 二、域名信誉实测

- **SPF**：`v=spf1 include:spf.chinaemail.cn -all` —— 已配置，允许 chinaemail 服务器代发。
- **DKIM**：签名域 `d=unqcare.com`、选择器 `s123456`，公钥已在 DNS（`s123456._domainkey.unqcare.com`）。**当前是 1024 位 RSA**，日发量 30 封够用，但建议让服务商升到 2048 位（Google 对 5k+/天 的发件人要求 2048）。
- **DMARC**：`p=none`（仅监控）。建议先跑两周、确认无自家误判，再改 `p=quarantine`。
- 结论：三项都具备，发件域与公司主体一致，这是相比 QQ 免费邮箱最大的改善——Mimecast / Office 365 这类企业网关按发件域信誉拦截时，不会再因为 `qq.com` 整段拒收。

## 三、投递实测（2026-12-08 20:42–20:46）

1. 自发自收（`xiang.chen@unqcare.com` → 自己）：进入 INBOX，邮件带 `DKIM-Signature: d=unqcare.com`，未被判垃圾。
2. **第三方认证验证**（发到 `check-auth@verifier.port25.com`，Port25 自动回报告）：

   ```
   SPF check:   pass
   iprev check: pass
   DKIM check:  pass
   HELO: smtpc119.chinaemail.cn ｜ 源 IP: 119.8.58.137
   SPF: smtp.mailfrom=xiang.chen@unqcare.com → pass
   ```

   SPF 与 DKIM 同时通过且对齐，DMARC（p=none）自然通过。这是换域最直接的收益：**发件域信誉不再是硬伤**。
3. 发到 `120112121@qq.com`：发送成功，无退信回弹。
4. 发送日志 `{"sent_now": 1, "failed": 0}`，SMTP 登录与投递链路正常。

## 四、代码与配置改动

- `config\outreach.json`
  - `sender.email` → `xiang.chen@unqcare.com`，`sender.website` → `https://www.unqcare.com`
  - 新增 `smtp`：host `s406k.chinaemail.cn`、port 465、user 企业邮箱、pass_file 指向凭据文件
  - 新增 `imap`：host `p406k.chinaemail.cn`、port 143、ssl=false
- `workers\send_mail.py`
  - 凭据读取改为兼容「授权码 / 密码」两种写法
  - 显示名改为「XiangGo Cheng | Jiakangshun」（域名与公司一致，避免显示名和发件域打架）
  - `Message-ID` 域名改为发件域（原为 qq.com）
- `workers\read_bounces.py`
  - 改为按 `config.imap` 登录（默认 SSL，企业邮箱走 143 明文）
  - 识别逻辑收紧：欢迎信等 postmaster 系统信不再误判为退信
  - 写入改为与历史合并，不再覆盖旧退信记录
- `tools\check_delivery.py`：新增，检查收件箱/垃圾箱与 SPF/DKIM 认证头

## 五、发信节奏

- 日上限仍 30 封（`limits.daily_cap`），间隔 45–90 秒，不并发。
- 队列只读 `send_queue_round2.csv`，只发 `action=send`（已验证 250）的地址，catch-all 需显式 `--include-risky`。
- 计划任务 `Waimao_SendDaily` 每天 17:30 不变，明天起自动用新身份发；当前已验证待发 35 组，两天发完。

## 六、两个提醒

1. 前 90 封是用 QQ 发的，**回复会回到 QQ 邮箱**。建议这周仍每天看一眼 QQ 收件箱，别漏掉回复；从明天起的新邮件回复统一走 unqcare。
2. 邮箱本地名是 `xiang.chen`（程翔拼音），对外显示名是 XiangGo Cheng。客户看到的是显示名，不影响；如果在意，可以让管理员加别名 `xianggo.cheng@unqcare.com`（同一信箱），后续改成别名更统一。
