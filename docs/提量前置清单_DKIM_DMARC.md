# 提量前置清单：DKIM 2048 / DMARC quarantine / 别名 / 日额度 30→50

> 用途：**可直接转发给 unqcare.com 邮箱管理员**的工单 + 我方验收与放量判定标准。
> 发件域：`unqcare.com`（邮箱服务商：chinaemail / Coremail，SMTP `s406k.chinaemail.cn:465`）
> 发信地址：`xiang.chen@unqcare.com`（显示名 XiangGo Cheng | Jiakangshun，佳康顺）
> 日期：2026-12-30 ｜ 申请人：程翔（佳康顺外贸）｜ 当前发送节奏：30 封/天、间隔 45–90 秒、不并发

---

## 0. 当前现状（2026-12-30 用公共 DNS 实测）

| 记录 | 主机名 | 当前值（摘要） | 状态 |
|---|---|---|---|
| SPF | `unqcare.com` TXT | `v=spf1 include:spf.chinaemail.cn -all` | ✅ 已配，Port25 实测 pass |
| DKIM | `s123456._domainkey.unqcare.com` TXT | `v=DKIM1; k=rsa; p=MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQ…` | ⚠️ **1024 位**，需升 2048 位（选择器仍用 `s123456`） |
| DMARC | `_dmarc.unqcare.com` TXT | `v=DMARC1; p=none; fo=1; ruf=mailto:dmarc@chinaemail.cn; rua=mailto:dmarc_report@chinaemail.cn` | ⚠️ `p=none` 仅监控，观察满两周后收紧到 `p=quarantine` |
| MX | `unqcare.com` | `mxa406k.chinaemail.cn`(5)、`mx406k.chinaemail.cn`(10) | ✅ |
| 出口 IP | — | `119.8.58.137`（`smtpc119.chinaemail.cn`） | ✅ iprev pass |

现状风险：DKIM 1024 位在 Gmail/Outlook 等收件方的评分里已是弱项（Google 对日发 5k+ 的发件人要求 2048 位，且趋势在往下压）；DMARC `p=none` 意味着域被仿冒时收件方不会替我们拦。这两项是日额度从 30 提到 50 的硬前提。

---

## 1. 可直接转发给邮箱管理员的工单

**工单标题**：【unqcare.com】DKIM 1024→2048 升级 + DMARC 收紧为 quarantine + 新增邮箱别名（共 3 项）

**给您的内容：**

您好，我方使用贵司企业邮（`unqcare.com`，发件账号 `xiang.chen@unqcare.com`，SMTP `s406k.chinaemail.cn:465`）向英国、荷兰的经销商发送外贸开发信（目前约 30 封/工作日，后续可能增至 50 封/天）。为提升送达率并防止域名被仿冒，请协助完成以下 3 项，均不改动现有邮箱的收发与登录配置：

1. **升级 DKIM 密钥 1024 → 2048 位**，选择器继续用 `s123456`（即更新 `s123456._domainkey.unqcare.com` 的 TXT 公钥），升级后请确认新发出的邮件带 2048 位 DKIM 签名。若贵司后台是「先发新公钥、再启用签名」，请提前告知切换时间窗。
2. **DMARC 策略收紧**：待 DKIM 升级并稳定运行 14 天（约 2027-01-13 之后）后，把 `_dmarc.unqcare.com` 从 `p=none` 改为 `p=quarantine`。建议分两步：先 `p=quarantine; pct=25`（或贵司支持的最小比例）观察 3 天，无合法误杀再 `pct=100`；`rua`/`ruf` 报表地址保持现有 `mailto:dmarc_report@chinaemail.cn` / `mailto:dmarc@chinaemail.cn`。
3. **新增邮箱别名 `xianggo.cheng@unqcare.com`**，指向同一信箱 `xiang.chen@unqcare.com`，并允许该别名用同一账号/密码通过 SMTP 发信（用于统一对外姓名与邮箱）。若贵司要求别名单独设登录密码，请告知，我方另行改配置。

期望完成时间：第 1 项 5 个工作日内；第 2 项在满足观察期后 3 个工作日内；第 3 项 5 个工作日内。

完成后请回复：DKIM 新公钥生效时间、DMARC 修改时间、别名是否可登录/可发信。谢谢！

---

## 2. 任务 A：DKIM 1024 → 2048（选择器 `s123456`）

### 2.1 管理员操作步骤

1. 登录企业邮箱管理后台 → 域名管理 → `unqcare.com` → 安全/发信认证 → DKIM 管理 → 选择器 `s123456`。
2. 将密钥长度改为 **2048 位**并重新生成，得到新的 TXT 记录（`v=DKIM1; k=rsa; p=<约 392 字符 base64>`）。
3. 在 DNS 服务商处更新 `s123456._domainkey.unqcare.com` 的 **TXT** 记录：
   - 一条 TXT 要拆成**两段** 255 字符以内的双引号字符串（如 `"v=DKIM1; k=rsa; p=…"` `"…"`），不要拆错字符，不要留换行；
   - 建议 TTL 临时改为 **300–600 秒**，便于回滚；
   - 保留旧记录内容备份（回滚用）。
4. 在邮箱后台启用新密钥签名并保存（部分 Coremail 版本需要点「验证」或等平台复核）。
5. 回复我方：切换时间（UTC+8）。

### 2.2 我方验收步骤（升级完成后执行）

```powershell
$py = "C:\Users\Administrator\AppData\Local\Programs\Python\Python311\python.exe"

# 1) 看 DNS 公钥长度：p= 以 MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA 开头 = 2048 位；
#    仍以 MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQ 开头 = 还是 1024 位
nslookup -type=txt s123456._domainkey.unqcare.com 8.8.8.8
nslookup -type=txt s123456._domainkey.unqcare.com 1.1.1.1

# 2) 发一封认证测试信（不写状态、不占日额度）
& $py workers\send_mail.py --test-to check-auth@verifier.port25.com
#    等 Port25 自动回信（几分钟），确认报告里：SPF pass / DKIM pass / DMARC pass，且 DKIM 头的 d=unqcare.com s=s123456

# 3) 抽查最近收件（收件箱/垃圾箱 + 认证头）
& $py tools\check_delivery.py --n 3
```

通过标准（全部满足才算 A 完成）：

- [ ] 两个公共 DNS 解析出的 `p=` 都是 2048 位前缀（`MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA`）。
- [ ] Port25 报告 `DKIM check: pass`，签名头 `s=s123456`，`d=unqcare.com`。
- [ ] `check_delivery.py` 抽查的邮件带 `DKIM-Signature` 且 `pass`；自发自收进收件箱。

### 2.3 升级后观察指标（7 天）

| 指标 | 采集方式 | 正常范围 | 异常处理 |
|---|---|---|---|
| DKIM 验签通过率 | `tools\check_delivery.py` 抽查 / Port25 复测 | 100% | 立即让管理员回滚旧密钥 |
| 退信率（周窗口） | `& $py workers\weekly_metrics.py --days 7` → 退信率 | ≤ 5% | 若升到 > 8% 暂停发信查退信原因 |
| 进垃圾箱 | 抽查 Gmail / Outlook / QQ 测试信箱 | 0 次进垃圾箱 | 复测 DKIM-Signature 与 SPF |
| 发信任务日志 | `logs\send_*.log` | 无认证报错、`failed=0` | — |

---

## 3. 任务 B：DMARC `p=none` → `p=quarantine`

### 3.1 前置条件（缺一不可）

- [ ] 任务 A 完成且连续观察 **≥ 14 天**（自 DKIM 2048 生效起算）无异常；
- [ ] 期间 `weekly_metrics.py` 的退信率 ≤ 5%；Port25 复测 SPF/DKIM/DMARC 全 pass；
- [ ] 确认只有本域企业邮（chinaemail）在用 `unqcare.com` 发信：公司其他系统/网站通知信若也发本域，要先核对其 SPF 与 DKIM，否则会被 quarantine 误杀（需管理员确认）。

### 3.2 管理员操作（建议分级）

1. 保持 `rua` 报表地址不变（`mailto:dmarc_report@chinaemail.cn`）。
2. 第 1 阶段 3 天：`v=DMARC1; p=quarantine; pct=25; fo=1; ruf=mailto:dmarc@chinaemail.cn; rua=mailto:dmarc_report@chinaemail.cn`
3. 第 2 阶段 3 天：`pct=50`（若服务商不支持 `pct` 可跳过分级，直接第 3 阶段）。
4. 第 3 阶段：`v=DMARC1; p=quarantine; pct=100; fo=1; ruf=…; rua=…`（`adkim`/`aspf` 保持默认宽松对齐 `r`，与 SPF `-all` 搭配已够）。
5. 全程 TTL 保持 600 秒以内，便于 5 分钟内回滚。

### 3.3 我方验收步骤

```powershell
nslookup -type=txt _dmarc.unqcare.com 8.8.8.8        # 看到 p=quarantine
& $py workers\send_mail.py --test-to check-auth@verifier.port25.com
# Port25 报告确认 DMARC pass；再向 Gmail/Outlook 各发 1 封测试信确认进收件箱
```

### 3.4 观察指标（`p=quarantine` 每周看）

| 指标 | 采集方式 | 通过线 |
|---|---|---|
| DMARC 合规率（本域外发） | `rua` 聚合报表（或管理员后台） | ≥ 99%，且失败全部来自非我方 IP |
| 我方被 quarantine 误杀 | 测试信进收件箱 / Port25 | 0 次 |
| 退信率 | `weekly_metrics.py --days 7` | ≤ 5% |
| 投诉/垃圾箱 | 测试信箱 + 退信原因里 5.7.x | 0 次 |

### 3.5 回滚

任何一项不达标：通知管理员把 `_dmarc.unqcare.com` 改回 `v=DMARC1; p=none; fo=1; ruf=mailto:dmarc@chinaemail.cn; rua=mailto:dmarc_report@chinaemail.cn`，等待 TTL 生效后复测，再定位失败源。

---

## 4. 任务 C：新增别名 `xianggo.cheng@unqcare.com`

### 4.1 发给管理员的申请话术（可整段复制）

> 您好，麻烦在我们的企业邮账号 `xiang.chen@unqcare.com` 上新增一个**邮箱别名（Alias）**：`xianggo.cheng@unqcare.com`。要求：
> 1）发往 `xianggo.cheng@unqcare.com` 的邮件进入 `xiang.chen@unqcare.com` 的同一个收件箱；
> 2）允许 `xianggo.cheng@unqcare.com` 作为发件人地址发出（同一账号登录 SMTP 即可，或按贵司规范单独开通，请说明登录名）；
> 3）不改变原账号 `xiang.chen@unqcare.com` 的任何现有配置与历史邮件。
> 原因：对外联络显示名是 XiangGo Cheng，邮箱统一成 `xianggo.cheng@unqcare.com` 更一致、客户更容易记住。
> 完成后请告知：别名是否可收发、SMTP 登录用哪个用户名。

### 4.2 别名启用后我方动作（代码/配置侧，另行安排）

- `config\outreach.json`：`sender.email`、`smtp.user`、`imap.user` 改为 `xianggo.cheng@unqcare.com`（`sender.name_en` 保持 XiangGo Cheng），凭据文件若需换密码同步更新；
- 重跑 `& $py workers\send_mail.py --test-to check-auth@verifier.port25.com` 确认 SPF/DKIM/DMARC 仍 pass、`Message-ID` 域仍为 `unqcare.com`；
- 旧地址 `xiang.chen@unqcare.com` 继续作为别名保留，客户回复旧信不丢。

---

## 5. 日额度 30 → 50 的放行判定标准

### 5.1 放行门槛（**全部满足**才可提量，缺一不可）

| # | 条件 | 数据来源 / 责任 | 通过线 |
|---|---|---|---|
| 1 | DKIM 2048 已生效，选择器 `s123456` | 公共 DNS + Port25（我方） | `p=` 为 2048 位前缀，DKIM pass |
| 2 | DKIM 2048 稳定运行 ≥ 14 天 | 日历 | 期间 0 次回滚 |
| 3 | DMARC `p=quarantine`（`pct=100`）已运行 ≥ 7 天且无合法误杀 | 管理员 `rua` 报表 + Port25 | 合规率 ≥ 99%，0 误杀 |
| 4 | 最近 14 天（≥ 10 个发送日）的退信率 ≤ 5% | `weekly_metrics.py --days 14` | ≤ 5%（按窗口内发送分组口径） |
| 5 | 无 5.7.x 信誉类退信 / 垃圾箱命中 | 退信原因 + `check_delivery.py` 抽查 | 最近 14 天 0 次 |
| 6 | 队列供给充足 | `daily_status.json` 的 `pending_total` | 可发 `action=send` 余量 ≥ 10 天 × 50 |
| 7 | 单日发送节奏保持安全线 | `config\outreach.json` | 间隔 45–90 秒、不并发不改 |
| 8 | 用户确认提量 | 用户（Captain 汇报后拍板） | 同意 |

### 5.2 建议节奏

1. 达标后先 7 天按 **40 封/天** 试跑（`limits.daily_cap=40`，子上限按比例：`followup_daily_cap` 15→20、`risky_daily_cap` 5→8）；
2. 40 封期间退信率 ≤ 5% 且 0 投诉/垃圾箱 → 再改 **50 封/天**；
3. 每次改配置前打 git tag（如 `pre-cap50-2026-01-05`），改完次日看 `weekly_metrics.py` 与 `daily_status.json`。

### 5.3 立即回退到 30 的熔断条件（任一触发）

- 3 天内退信率（周窗口）> 8%；
- 出现任何收件方投诉/拒收提示（5.7.x、blocked、spam complaint）；
- 测试信进垃圾箱或 DMARC 出现本域失败；
- 发送任务出现成批失败（`failed_total` 骤增）。

回退动作：`limits.daily_cap` 改回 30（并还原子上限），在 `logs/` 记录原因，通知管理员复查。

### 5.4 变更记录

| 日期 | 动作 | 操作人 | 结果/指标 |
|---|---|---|---|
| 2026-12-30 | 提交本清单并转发管理员 | 程翔 | 待管理员回复 |
| | DKIM 2048 生效 | | |
| | DMARC quarantine 生效 | | |
| | 别名生效 | | |
| | 30 → 40 → 50 放量 | | |
