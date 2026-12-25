# 首批 200 家英国 / 荷兰康复器材经销商名单 — 采集说明

生成日期：2026-12-03　脚本：`workers/collect_dealers.py`（v3）　产出：`data/clean/leads_uk_nl_200.csv` / `.xlsx`

---

## 1. 这批名单是什么

面向陆鸿系（车头 / 佳康顺 / 福宏）出海欧洲的**第一层渠道客户**：英国与荷兰的移动辅具、康复器材、居家照护用品**经销商 / 零售门店 / 租赁服务商**。这层客户本身就在卖电动轮椅、代步车、护理床、移位机，是"整机出口 + 贴牌"最直接的落点。

规模：200 家（GB 120 / NL 80），覆盖英国 100 个城镇、荷兰 70 个城镇，全部为可核验的实体门店或区域连锁，**不含**纯电商代发、不含品牌商自营店。

## 2. 数据从哪来（全部为公开 B2B 商务信息）

| 来源 | 国家 | 抓取方式 | 产出 |
|---|---|---|---|
| DHCare（原 Invacare UK）经销商查询页 | GB | 一次拉全量 dealer locator（344 个点位） | 120 条 |
| Invacare NL dealerlocator | NL | 索引里 156 个节点页逐个解析 | 33 条 |
| Van Os Medical 12 个分省经销商页 | NL | 抓分省页外链 + 逐站首页富化 | 41 条 |
| Direct Healthcare Group NL 联系页 | NL | 按名称/地址/电话/邮箱行块解析 | 6 条 |

选择这条路线的原因：欧盟海关不公开企业级单证（UCC 15/47 + GDPR），德国 UWG §7 又基本封死冷邮件，所以欧洲的名单只能从**厂商公开的经销商网络、展会名录、行业协会**里长出来。经销商查询页是厂商自己公开的招商资产，字段规范（名称/地址/邮编/电话/邮箱/官网齐全），比爬搜索引擎稳定得多——DuckDuckGo 与 Bing 在本机网络下均不可用，Overpass/OSM 也反复 504，这条路线是当前环境下唯一能稳定出量的口子。

## 3. 字段口径

| 字段 | 口径 |
|---|---|
| `id` | L001–L120 英国，L121–L200 荷兰 |
| `company` | 门店/公司名，已清洗掉口号、栏目名、截断残片 |
| `city` / `postcode` | 英国按「地址串中邮编前的地名」解析，复合地名（Staines upon Thames、Burton upon Trent、Bognor Regis）单独处理；荷兰按「邮编后的城市」解析，剔除 Nederland / 门牌号 / 网页栏目词 |
| `email` | 优先本站同域邮箱，其次 info/sales/verkoop 等通用前台；**厂商邮箱（invacare/vanos/sunrise 等）一律置空**，图片文件名误匹配（`chosen-sprite@2x.png` 之类）已过滤 |
| `email_type` | `corp_generic` 119 / `corp_named` 73 / `none` 8 |
| `brands_carried` | 该经销商在页面/名录里出现的品牌（invacare / van os / dhg / alber / küschall / pride 等），用于判断"已在卖同类产品" |
| `icp_score` / `tier` | 按 `config/icp.yaml` 权重打分：品类匹配、有官网、有邮箱、有电话、是零售/租赁渠道。A ≥ 85（181 条）、B 70–84（13 条）、C < 70（6 条） |
| `status` | A/B → `reachable`，C → `watch`（缺邮箱，先补再发） |
| `source` / `source_url` | 可回溯到具体经销商页，便于人工复核 |

## 4. 质检结果

- 200 条，无重复邮箱、无重复官网域、无厂商邮箱泄漏；
- 有邮箱 192（96.0%）、有电话 194、有官网 193；
- 城市字段无残留整串地址、无 "Nederland" 尾巴、无门牌号；4 条网站未公示邮编，`city` 留空（已标 watch，人工补）；
- 名称无标语串、无截断小写残片。

## 5. 已知限制与人工复核点

1. **8 条无邮箱**（多为只有电话的小店 + 4 条 tier_C）：建议先电话确认采购联系人，再补邮箱，不要盲目发。
2. **同一连锁多分支**：Vegro（Amsterdam / Emmen）、Medipoint（Breda / Coevorden / Zutphen）、Meyra（Amsterdam / Nieuwegein / Rotterdam）在广州/区域仓层面是同一集团，首轮触达**每个集团只发一封**，避免同域多投被判定骚扰。
3. **Basketball Experience NL**（Sprang-Capelle）：确实是 Invacare 运动轮椅/手摇车经销商，属边缘品类，是否保留按你们的产品线定。
4. 荷兰部分小店（Zorgoutlet、Scootmobielaanhuis 等）只有 `info@` 前台邮箱，回复率会低于英国的中型连锁。

## 6. 复现与扩量

```powershell
cd D:\@kaifa\waimao
python workers\collect_dealers.py      # 约 6–8 分钟，产出 csv + xlsx + collect_log.json
```

漏斗：UK 344 → 去重 249；NL Invacare 156 节点 → 33、Van Os 114 域 → 41、DHG 219 行 → 6，合计 NL 184。**NL 还有约 100 家未取用**，UK 还有 129 家备选，要扩到 300–500 家不用换源，只要改 `pick` 的配额。

后续可加的口子（本轮已验证存在、但被挡住）：BHTA `find-a-member`（需破 admin-ajax action）、REHACARE 展商检索（路径待定）、Naidex（403 需绕）。若要德国/法国，德国只能走"入站 + 展会 + 协会名录"，冷邮件在 UWG §7 下等同禁止。

## 7. 下一步

1. 人工抽检 30 条（建议抽 GB 15 / NL 15），核对名称、城市、邮箱三项；
2. 按集团去重后的实际可发量约 185 封，先发英国（PECR 下 B2B 冷邮件合法，须带退订）；荷兰同为 opt-out 制，可发；
3. 首轮话术按"我们是中国做电动轮椅/代步车整机的工厂，是否愿意看一款针对欧洲窄街道的 4 轮机型"切，不要一上来报价格表；
4. 回复进 `data/` 后回写 `status`，把 A 档转成"已接触"，两周未回再进第二轮。
