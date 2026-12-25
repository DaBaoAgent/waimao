# 发信执行说明 — QQ 邮箱通道与额度控制

更新：2026-12-04　脚本：`workers\send_mail.py`（发送）、`workers\render_outbox.py`（预览）、`config\outreach.json`（身份与额度）

---

## 1. 账号与通道

| 项 | 值 |
|---|---|
| 发件账号 | 1361098634@qq.com（授权码从 `D:\BaiduSyncdisk\2 @AI编程\账号\QQ邮箱授权码.txt` 运行时读取，不写进仓库） |
| SMTP | smtp.qq.com:465（SSL），登录测试已通过 |
| 显示名 | `XiangGo Cheng \| Fuhong Medical` |
| 回信地址 | 同上（Reply-To 指向本账号） |

## 2. QQ 邮箱一天能发多少（官方口径 + 实践口径）

**官方不公开具体数值。** 腾讯帮助中心只说有三档阶梯限制：超每分钟、超每小时、超每日分别禁发若干分钟/小时/当天，数值"属安全保密数据，恕不公开"；触发后返回 `550 Sender frequency limited`，严重时账号被冻结。

社区实践口径：
- 网页端老号一次性可发 500 封，但**不可持续**，几天就会被限；
- **SMTP 发信，个人 QQ 邮箱稳定在 50 封/天以内**，新号更低；
- 超过阈值不是"发不出"，而是账号被临时/长期封禁，连带正常邮件也发不了。

**我们采取的口径（保守）**：30 封/天封顶，单封间隔 45–90 秒，不并发，周末不发（周六周日发出的 B2B 邮件会被周一的新邮件埋掉，脚本自动跳过，加 `--force` 才发）。按 30 封/天算，171 封约 **6 个工作日**清完。

## 3. 送达率风险（必须知道）

qq.com 发件到 Gmail / Outlook / 英国本地邮件网关，**大概率被判低信誉来源**：免费邮箱没有自有域名、没有 SPF/DKIM 对齐、历史投诉记录不可控。表现是进垃圾箱或静默丢弃，退信率反而不高（更难看）。

缓解办法（按性价比排序）：
1. **纯文本、无附件、无图片、无短链**——已在模板里做到；
2. 单日量压低、每封都带对方公司名与城市（已做）；
3. 两周内不要换账号、不要一天发两批；
4. **两周后切 `jiakangshun.com` 企业域**（SPF + DKIM + DMARC，独立子域如 `outreach@`），QQ 号只留作回复收件箱。这一步能把进箱率从"看运气"提到"可测"。

## 4. 身份与产品口径（已定稿）

- 发件人：**XiangGo Cheng**，佳康顺总经理（General Manager, Jiakangshun）
- 产品线：**福宏 Fuhong Medical**（对外只说"our factory"）
- 认证口径：**CE（EU MDR 2017/745）+ ISO 13485**；FDA / UKCA / TÜV 报告等对方问了再给，不在首封里堆证书
- 主推：4 轮代步车，1.1 m 转弯半径、25 cm 越障；荷兰版同款 scootmobiel 表述

## 5. 脚本怎么用

```powershell
# 预览（不发送）
python workers\render_outbox.py --limit 3
python workers\send_mail.py --dry-run --limit 5

# 发一封测试给自己
python workers\send_mail.py --test-to 120112121@qq.com

# 发送当日额度（脚本自己按 warmup/日上限截断）
python workers\send_mail.py
python workers\send_mail.py --country GB        # 只发英国
```

状态文件 `data\clean\send_state.json`：已发的不再重发，失败的单列，按天计数。

## 5.1 静默计划任务（已挂）

| 项 | 值 |
|---|---|
| 任务名 | `Waimao_SendDaily` |
| 触发 | 每天 17:30（北京时间，对应英国 09:30 GMT）；周六日脚本自行跳过 |
| 动作 | `wscript.exe "D:\@kaifa\waimao\tools\run_send.vbs"`（Run 0，无窗口） |
| 运行身份 | Administrator，交互式登录时运行；`StartWhenAvailable`，错过会在开机后补跑 |
| 日志 | `D:\@kaifa\waimao\logs\send_YYYYMMDD_HHMM.log`（每次一行一条结果） |
| 幂等 | 已发组记在 `send_state.json`，重复触发不会重发 |
| 暂停 | 新建空文件 `data\clean\SEND_PAUSE`，脚本检测到就跳过当天；删掉即恢复 |
| Python | `C:\Users\Administrator\AppData\Local\Programs\Python\Python311\python.exe`（系统装的正规解释器，不依赖沙箱路径） |

手动跑一次：`Start-ScheduledTask -TaskName "Waimao_SendDaily"`；看结果：`Get-Content logs\send_*.log -Tail 20`。

## 6. 今天已发生

- 13 封英国 A 档（G001–G013）已发出，0 失败；测试信 2 封发到 120112121@qq.com；
- 今日额度 15 封已用满，系统自动停；
- 说明：前 13 封用的是切换前的名字 "Sean Cheng"，后续全部为 **XiangGo Cheng**（收件人各自只看一封，不影响判断，但内部记录以 G001–G013 标注旧名）。

## 7. 接下来

排期：待发 171 封（GB 100 / NL 71），30 封/天、周末停。

| 日期 | 发 |
|---|---|
| 12/4 五（今天 17:30） | 15（补到今天满 30） |
| 12/5–12/6 周末 | 不发 |
| 12/7 一 | 30 |
| 12/8 二 | 30 |
| 12/9 三 | 30 |
| 12/10 四 | 30 |
| 12/11 五 | 30 |
| 12/14 一 | 21（清完） |

1. 每天 17:30 自动发，GB 优先、NL 穿插；
2. 每天看一次返回邮件的退信（`Mail Delivery System`），退信地址标 `invalid` 并不再发；
3. 有回复的当天回，`status` 改 `quoted` / `nurture` / `opt_out`；
4. 要临时停一天，建 `data\clean\SEND_PAUSE` 空文件即可。
