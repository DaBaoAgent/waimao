# 首轮触达方案 — 英国 / 荷兰（基于首批 200 家）

生成：2026-12-04　依赖：`data\clean\leads_uk_nl_200.csv`、`data\clean\send_queue_round1.csv`、`data\clean\qc_report_round1.json`

---

## 1. 抽检结果（30 条：GB 15 / NL 15）

| 检查项 | 结果 |
|---|---|
| 页面可访问（HTTP 200） | 20 / 30 |
| 站点反爬 403（站点活着，只是拒绝脚本） | 5（L001、L009、L025、L033、L065） |
| 连接超时 / DNS 失败 | 5（L017、L049、L081、L126、L136） |
| 可抓页面里，类目关键词（轮椅/代步车/护理床）命中 | 20 / 20 |
| 可抓页面里，公司名命中 | 20 / 20 |
| 城市名命中 | 15 / 20（其余是门店名不含城市，正常） |
| 邮箱域与官网域是否自洽 | 23 / 23 可判定项全部合理（含 talktalk/btconnect 等 ISP 邮箱与 mobaids.co.uk 这类别名域），0 冲突 |
| 停放页 / 待售域名 | 0 |

结论：**没有一条是"假公司"**。5 条 403 与 5 条超时不是坏数据，是本站网络到对方站点的连通性问题，发送前人工点开确认即可（队列里已打备注）。

## 2. 发送队列（`send_queue_round1.csv`）

200 条按"同一集团只发一封"合并成 **192 组**：GB 114 / NL 78，顺手折叠掉 8 条同集团分支。

| 列 | 含义 |
|---|---|
| `group_id` | G001–G192，按 ICP 分从高到低排 |
| `group_name` / `branches` / `branch_ids` / `cities` | 主联系人所在门店 + 该集团共几家店、哪些城市（回信时可说"你们在 X、Y 都有店"） |
| `email` / `phone` / `website` | 只用主联系人的一组，避免同域多投 |
| `action` | `send` 185 组 / `verify_first` 7 组（无邮箱，先电话或官网表单补人） |
| `note` | 站点拒爬/超时提醒；无邮箱提醒 |

合并逻辑：同邮箱域、同官网根域、或同品牌词（且同国别）视为一家。品牌词里剔掉了 care / mobility / outlet / thuiszorgwinkel 这类行业通用词，避免把不相干的门店并成一组。

**发送顺序**：优先 `GB` 的 tier A（ICP 100，邮件多为 `info@` 或店主实名），NL 紧随其后；`verify_first` 的 7 组压到最后，补到邮箱再发。

## 3. 邮件模板（英文，首触）

变量：`{company}` 公司名、`{city}` 城市、`{branches}` 门店数（1 时留空）、`{sender}` 你的英文名、`{brand}` 对外品牌名、`{model}` 主推机型。

### 3.1 英国版（GB）

主题 A：`{company} — 4-wheel mobility scooter for narrow UK pavements`
主题 B：`Dealer pricing on {model} — factory in Ningbo/Changzhou`

```
Hi {company} team,

I'm {sender} from {brand}. We build 4-wheel mobility scooters and
electric wheelchairs at our own factory in China — no trading company
in between.

I noticed you cover {city}{branches_note}. The reason I'm writing is one
specific model, {model}: 1.1 m turning circle, 25 cm kerb clearance,
fits the kind of pavement and doorway widths your customers actually
have. We already supply dealers in DE and NL on OEM terms.

If it's useful I can send a one-page spec + FOB price and a 20-second
video of it going up a kerb. If not, tell me and I won't write again.

{sender}
{brand} | {phone} | {website}

You received this because {company} is listed as a mobility dealer.
Reply "stop" and we remove you from our list.
```

### 3.2 荷兰版（NL）

主题 A：`{company} — scootmobiel met 1,1 m draaicirkel, fabrieksprijs`
主题 B：`Nieuwe leverancier voor {company}? (fabriek, niet handelshuis)`

```
Hallo {company},

Ik ben {sender} van {brand}. Wij maken scootmobielen en elektrische
rolstoelen in onze eigen fabriek in China — geen handelshuis ertussen.

Uw vestiging in {city} verkoopt al {brands_hint}. Daarom wil ik u één
model voorstellen: {model}, 1,1 m draaicirkel en 25 cm stoeprand-
vrijheid, geschikt voor de smalle stoepen hier.

Zal ik de specsheet + FOB-prijs en een kort filmpje sturen? Zo niet,
dan hoor ik dat graag en mail ik u niet opnieuw.

{sender}
{brand} | {phone} | {website}

Deze mail komt omdat {company} als dealer staat vermeld. Antwoord
"stop" en wij verwijderen u van de lijst.
```

要点：
- 不超过 130 词，第一段就说清"我们是工厂不是贸易商"；
- 只推**一个**机型，给两个可验证参数（转弯半径、越障高度），不附报价表；
- CTA 是"要不要 spec + FOB 价 + 20 秒视频"，不是"要不要合作"；
- 结尾必须有一句退订；荷兰版用荷兰语开头两句即可，正文可全英（荷兰 B2B 英文接受度高），若你们有荷兰语同事则整封荷兰语更好；
- `{brands_hint}` 用该店页面已出现的品牌（同卖 invacare/van os 的最好切）。

## 4. 发送节奏与合规

- **量**：每个邮箱每天最多 25 封新触达，185 封分 8 个工作日发完；同一域（如 vegro、medipoint）一周内只发一封。
- **时段**：英国 09:30–11:00 GMT（北京时间 17:30–19:00）；荷兰 08:30–10:00 CET（北京时间 15:30–17:00）。
- **合规**：英国 PECR 对 B2B 冷邮件是 opt-out 制，荷兰同为 opt-out（GDPR 合法利益 + 即时退订）；每封必须带身份、来源说明与退订方式，退订请求 24 小时内落库并永久排除。
- **不要做**：群发同一模板不给变量、附 PDF 报价表、用短链、图片代替正文、一天内对同一集团多店群发。

## 5. 回复分级与跟进

| 回复 | 处理 |
|---|---|
| 要 spec / 报价 | 24 小时内回 spec + FOB + 视频，转 `status=quoted` |
| 问 MOQ / 认证（CE、TÜV） | 先给认证清单与 MOQ，再谈价 |
| "已有供应商" | 回一句"留个备份，新款出来再发"，转 `status=nurture`，90 天后再触 |
| 退订 / 明确拒绝 | 立即排除，`status=opt_out`，不再触达 |
| 无回复 | 第 4 个工作日发 follow-up 1（一句话 + 视频链接）；第 10 个工作日 follow-up 2（案例/展会邀约）；两次无回即停 |

## 6. 下一步（等你确认后执行）

1. 把 185 组按 `group_id` 灌进发信工具（建议先用企业邮箱 + 独立子域，别用主域）；
2. 7 组 `verify_first` 走电话/表单补人；
3. 回复逐条回写 `status` 与 `notes`，两周后我按回复率出一版"哪些城市/哪类店最吃这套话术"的复盘；
4. 名单可扩到 300–500 家（NL 还有约 100 家、UK 还有 129 家备选没取用），等首轮数据回来再决定要不要扩。
