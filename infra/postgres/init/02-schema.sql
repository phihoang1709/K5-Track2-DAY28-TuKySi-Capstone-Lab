-- Chạy trên db `capstone` (POSTGRES_DB). Schema + grant + publication.
\set ON_ERROR_STOP on

CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA crm;
CREATE SCHEMA erp;
CREATE SCHEMA serving;

CREATE TABLE crm.accounts (
  id          text PRIMARY KEY,          -- C-1001...
  display_name text NOT NULL,
  region      text NOT NULL,
  segment     text NOT NULL CHECK (segment IN ('sme','mid','enterprise')),
  status      text NOT NULL CHECK (status IN ('active','paused','pending')),
  credit_vnd  bigint NOT NULL CHECK (credit_vnd >= 0),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE erp.orders (
  id          text PRIMARY KEY,          -- O-...
  account_id  text NOT NULL REFERENCES crm.accounts(id),
  amount_vnd  bigint NOT NULL CHECK (amount_vnd >= 0),
  status      text NOT NULL CHECK (status IN ('draft','confirmed','paid')),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE erp.credit_requests (
  id              text PRIMARY KEY,      -- R-<so>
  account_id      text NOT NULL REFERENCES crm.accounts(id),
  requested_vnd   bigint NOT NULL CHECK (requested_vnd > 0),
  reason          text,
  status          text NOT NULL CHECK (status IN ('submitted','approved','rejected')),
  idempotency_key text NOT NULL UNIQUE,
  updated_at      timestamptz NOT NULL DEFAULT now()
);

-- Phan quyen toi thieu quyen (docs/SERVICES.md)
GRANT USAGE ON SCHEMA crm, erp TO cdc, agent_app;
GRANT SELECT ON ALL TABLES IN SCHEMA crm, erp TO cdc, agent_app;
GRANT USAGE ON SCHEMA serving TO ingest, agent_app;
GRANT USAGE, CREATE ON SCHEMA serving TO ingest;
ALTER DEFAULT PRIVILEGES IN SCHEMA serving GRANT SELECT, INSERT, UPDATE ON TABLES TO ingest;
-- agent_app doc CRM/ERP/serving (SERVICES.md) — bang serving do pipeline tao o CP3
GRANT SELECT ON ALL TABLES IN SCHEMA serving TO agent_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA serving GRANT SELECT ON TABLES TO agent_app;
ALTER DEFAULT PRIVILEGES FOR ROLE ingest IN SCHEMA serving GRANT SELECT ON TABLES TO agent_app;
-- agent_app chi DUOC doc, tru INSERT vao erp.credit_requests
GRANT INSERT ON erp.credit_requests TO agent_app;

-- CDC: publication cho Debezium (CP2), 3 bang theo DATA-SPEC
CREATE PUBLICATION day28_publication FOR TABLE crm.accounts, erp.orders, erp.credit_requests;
