# waimao · 陆鸿系品牌 AI 外贸获客系统

用一套自建系统，把海外 B 端买家持续变成询盘、样品单与经销合同。

服务四个主体：**陆鸿 IP**（信任资产）、**新芝动力车头**（尖刀产品）、**福宏**（主力供给）、**佳康顺**（出海品牌载体）。

## 先读这个

- 完整方案与调研：[docs/开发报告_AI外贸获客系统_v1.md](docs/开发报告_AI外贸获客系统_v1.md)
- ICP 与国别策略（可执行配置）：[config/icp.yaml](config/icp.yaml)
- 数据模型：[sql/schema.sql](sql/schema.sql)

## 三条不能忘的结论

1. **没有能买来即全自动的平台**。数据层买、编排层自建、触达层用托管服务。
2. **德国不能发冷邮件**（UWG §7），德国只走进站、展会、协会名录。
3. **LinkedIn 不做自动化**（2026 年已执法到厂商级），只做人工半自动。

## 目录约定

```
waimao/
├─ docs/     开发报告、合规模板、运营手册
├─ config/   icp.yaml（ICP 与国别规则）、序列模板
├─ sql/      schema.sql 与迁移脚本
├─ workers/  collector / enricher / scorer / quoter（Python 3.13）
├─ flows/    n8n 导出的 workflow JSON
├─ data/     raw / clean / exports（大文件不入库）
└─ ops/      runbook、周报模板、LIA 留档
```

## 环境

- 本机（公司2）：Windows，Node 22 / Python 3.13 / Git 2.55，**无 Docker**
- 常驻服务（Postgres、n8n、EspoCRM、Chatwoot）建议放云主机 Docker 部署，本机只做开发调试

## 下一步

见报告第九章「未来 7 天动作清单」。先从"产品合规口径 + 存量客户导出"两件事开始，这两件决定后面所有动作的方向。
