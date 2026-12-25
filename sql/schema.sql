-- 外贸获客系统 · 核心数据模型
-- Postgres 16+ ／ 与 config/icp.yaml、docs/开发报告 第 4.3 节对应
-- 原则：一切外发动作可追溯到"依据哪条 consent、哪个国家规则"

CREATE EXTENSION IF NOT EXISTS vector;   -- 语义去重 / 相似客户检索

-- ============ 企业 ============
CREATE TABLE companies (
  id              BIGSERIAL PRIMARY KEY,
  name            TEXT NOT NULL,
  name_norm       TEXT NOT NULL,              -- 归一后的名称，用于实体合并
  domain          TEXT UNIQUE,                -- 归一后的主域，去重唯一键
  country         CHAR(2),                    -- ISO-3166-1 alpha-2
  city            TEXT,
  segment         TEXT,                       -- dealer / oem / clinic / care / ecom / adapter
  size_band       TEXT,                       -- micro / small / mid / large
  brands_carried  TEXT[],                     -- 代理的品牌
  channels        TEXT[],                     -- retail / online / rental / oem
  cert_flags      JSONB DEFAULT '{}',         -- {ce:true, fda_510k:false, iso13485:true}
  icp_score       NUMERIC(5,2),
  status          TEXT DEFAULT 'new',         -- new / reachable / watch / contacted / customer / excluded
  source          TEXT,                       -- maps / trade_show / association / customs / manual
  source_detail   JSONB,
  first_seen_at   TIMESTAMPTZ DEFAULT now(),
  last_activity_at TIMESTAMPTZ,
  notes           TEXT,
  embedding       VECTOR(1024)                -- 客户简报向量，用于找"像这类客户"的新目标
);

CREATE INDEX ON companies (country, segment);
CREATE INDEX ON companies (icp_score DESC);
CREATE INDEX ON companies (status);

-- ============ 联系人 ============
CREATE TABLE contacts (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  name          TEXT,
  role          TEXT,                          -- purchasing / owner / therapist / marketing
  email         TEXT,
  email_norm    TEXT,
  email_type    TEXT,                          -- corp_named / corp_generic / personal
  email_status  TEXT DEFAULT 'unverified',     -- unverified / valid / risky / invalid
  linkedin_url  TEXT,
  phone         TEXT,
  country       CHAR(2),
  language      TEXT,
  created_at    TIMESTAMPTZ DEFAULT now(),
  UNIQUE (email_norm)
);

CREATE INDEX ON contacts (company_id);
CREATE INDEX ON contacts (email_status);

-- ============ 信号（为什么"现在"联系他） ============
CREATE TABLE signals (
  id            BIGSERIAL PRIMARY KEY,
  company_id    BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  type          TEXT NOT NULL,                 -- new_store / new_line / hiring / trade_show / funding / mna
  summary       TEXT,
  evidence_url  TEXT,
  strength      NUMERIC(3,2) DEFAULT 0.5,      -- 0-1
  detected_at   TIMESTAMPTZ DEFAULT now(),
  expires_at    TIMESTAMPTZ
);

CREATE INDEX ON signals (company_id, detected_at DESC);

-- ============ 合规证据链 ============
CREATE TABLE consent (
  id            BIGSERIAL PRIMARY KEY,
  contact_id    BIGINT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
  jurisdiction  CHAR(2) NOT NULL,
  basis         TEXT NOT NULL,                 -- legitimate_interest / opt_in / implied_consent / opt_out
  evidence      TEXT,                          -- 来源 URL、时间戳、表单截图路径
  policy_ref    TEXT,                          -- 命中的国别规则，如 "GB:pecr_b2b_optout"
  recorded_at   TIMESTAMPTZ DEFAULT now(),
  revoked_at    TIMESTAMPTZ
);

CREATE INDEX ON consent (contact_id);

CREATE TABLE lia_records (
  id            BIGSERIAL PRIMARY KEY,
  jurisdiction  CHAR(2) NOT NULL,
  purpose       TEXT NOT NULL,
  necessity     TEXT,
  balancing     TEXT,
  safeguards    TEXT,
  signed_by     TEXT,
  signed_at     TIMESTAMPTZ,
  review_at     TIMESTAMPTZ
);

-- ============ 序列与触达 ============
CREATE TABLE sequences (
  id          BIGSERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  country     CHAR(2),
  language    TEXT,
  channel_mix TEXT[],
  steps       JSONB NOT NULL,                  -- [{day,channel,hook,ask,template_id}]
  active      BOOLEAN DEFAULT true,
  created_at  TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE touches (
  id            BIGSERIAL PRIMARY KEY,
  sequence_id   BIGINT REFERENCES sequences(id),
  contact_id    BIGINT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
  company_id    BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  channel       TEXT NOT NULL,                 -- email / linkedin / whatsapp / phone / trade_show
  step_no       INT,
  template_id   TEXT,
  subject       TEXT,
  body_hash     TEXT,                          -- 内容指纹，防重复发送
  sent_at       TIMESTAMPTZ,
  status        TEXT DEFAULT 'queued',         -- queued / blocked_by_compliance / sent / failed
  blocked_reason TEXT,
  approved_by   TEXT,                          -- 人审闸门：谁放行的
  UNIQUE (contact_id, sequence_id, step_no, channel)
);

CREATE INDEX ON touches (sent_at DESC);
CREATE INDEX ON touches (status);

CREATE TABLE events (
  id          BIGSERIAL PRIMARY KEY,
  touch_id    BIGINT REFERENCES touches(id) ON DELETE CASCADE,
  type        TEXT NOT NULL,                   -- delivered / open / click / reply / bounce / unsub / complaint
  meta        JSONB,
  occurred_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX ON events (type, occurred_at DESC);

-- ============ 回复与商机 ============
CREATE TABLE replies (
  id          BIGSERIAL PRIMARY KEY,
  contact_id  BIGINT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
  touch_id    BIGINT REFERENCES touches(id),
  intent      TEXT,                            -- interested / quote_request / sample_request / not_now / unsubscribe / ooo
  confidence  NUMERIC(3,2),
  summary     TEXT,
  next_action TEXT,
  owner       TEXT,
  handled_at  TIMESTAMPTZ,                     -- 目标：4 小时内
  created_at  TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE deals (
  id          BIGSERIAL PRIMARY KEY,
  company_id  BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  stage       TEXT DEFAULT 'lead',             -- lead / qualified / sample / quote / negotiation / won / lost
  amount_usd  NUMERIC(12,2),
  product     TEXT[],                          -- wheelchair_power_addon / power_wheelchair / ...
  owner       TEXT,
  opened_at   TIMESTAMPTZ DEFAULT now(),
  closed_at   TIMESTAMPTZ
);

-- ============ 全局抑制名单（优先级最高） ============
CREATE TABLE suppression (
  id          BIGSERIAL PRIMARY KEY,
  email_norm  TEXT,
  domain      TEXT,
  reason      TEXT NOT NULL,                   -- unsubscribe / customer / competitor / complaint / hard_bounce
  scope       TEXT DEFAULT 'global',           -- global / brand
  added_at    TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX ON suppression (email_norm);
CREATE INDEX ON suppression (domain);

-- ============ 审计日志 ============
CREATE TABLE audit_log (
  id          BIGSERIAL PRIMARY KEY,
  actor       TEXT,                            -- 人 或 agent 名
  action      TEXT NOT NULL,
  object_type TEXT,
  object_id   BIGINT,
  detail      JSONB,
  at          TIMESTAMPTZ DEFAULT now()
);

-- ============ 常用视图 ============
-- 每周名单产出
CREATE VIEW v_weekly_intake AS
SELECT date_trunc('week', first_seen_at)::date AS week,
       country, segment, source, count(*) AS n
FROM companies
GROUP BY 1,2,3,4
ORDER BY 1 DESC;

-- 序列健康度（送达 / bounce / 回复）
CREATE VIEW v_sequence_health AS
SELECT s.name,
       count(*) FILTER (WHERE e.type = 'delivered') AS delivered,
       count(*) FILTER (WHERE e.type = 'bounce')    AS bounced,
       count(*) FILTER (WHERE e.type = 'reply')     AS replied,
       count(*) FILTER (WHERE e.type = 'unsub')     AS unsub
FROM sequences s
JOIN touches t ON t.sequence_id = s.id
LEFT JOIN events e ON e.touch_id = t.id
GROUP BY s.name;
