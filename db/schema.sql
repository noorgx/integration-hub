-- Integration hub schema. Exactly-once intake rests on one unique key; the audit log is hash-chained.

CREATE TABLE IF NOT EXISTS inbox (
  provider     text        NOT NULL CHECK (provider IN ('payflow', 'crm', 'ledger')),
  event_id     text        NOT NULL CHECK (length(event_id) BETWEEN 1 AND 128),
  event_type   text        NOT NULL,
  payload      jsonb       NOT NULL,
  received_at  timestamptz NOT NULL DEFAULT now(),
  deliveries   int         NOT NULL DEFAULT 1,          -- how many times the provider sent it
  workflow_id  text        NOT NULL,
  status       text        NOT NULL DEFAULT 'accepted' CHECK (status IN ('accepted', 'done', 'dead')),
  started_at   timestamptz,                               -- workflow start confirmed by the dispatcher (outbox)
  PRIMARY KEY (provider, event_id)
);
CREATE INDEX IF NOT EXISTS inbox_unstarted_idx ON inbox (received_at) WHERE started_at IS NULL;
CREATE INDEX IF NOT EXISTS inbox_received_idx ON inbox (received_at DESC);
CREATE INDEX IF NOT EXISTS inbox_status_idx ON inbox (status) WHERE status <> 'done';

CREATE TABLE IF NOT EXISTS subscriptions (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  url         text NOT NULL CHECK (url ~ '^https?://'),
  secret      text NOT NULL,
  event_types text[] NOT NULL CHECK (cardinality(event_types) > 0),
  active      boolean NOT NULL DEFAULT true,
  created_at  timestamptz NOT NULL DEFAULT now()
);

-- Outbound deliveries: one row per (subscription, event); attempts counted, never duplicated.
CREATE TABLE IF NOT EXISTS deliveries (
  subscription_id uuid NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
  event_key       text NOT NULL,
  attempts        int  NOT NULL DEFAULT 0,
  status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'dead')),
  last_status     int,
  last_error      text,
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (subscription_id, event_key)
);

CREATE TABLE IF NOT EXISTS dead_letters (
  id          bigserial PRIMARY KEY,
  kind        text NOT NULL CHECK (kind IN ('payment_sync', 'delivery')),
  ref         text NOT NULL,                 -- provider:event_id or subscription:event_key
  workflow_id text NOT NULL,
  reason      text NOT NULL,
  attempts    int  NOT NULL,
  payload     jsonb NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  replayed_at timestamptz,
  replay_workflow_id text
);
CREATE UNIQUE INDEX IF NOT EXISTS dead_letters_open_ref ON dead_letters (kind, ref) WHERE replayed_at IS NULL;

-- Operator commands (replays) for the dispatcher, the same outbox pattern as the inbox.
CREATE TABLE IF NOT EXISTS commands (
  id          bigserial PRIMARY KEY,
  kind        text NOT NULL CHECK (kind IN ('replay')),
  payload     jsonb NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  started_at  timestamptz
);

-- Tamper-evident audit log: hash = sha256(prev_hash || canonical row). Append through audit_append() only.
-- The timestamp is hashed as epoch microseconds: timestamptz::text depends on the session time zone.
CREATE TABLE IF NOT EXISTS audit_log (
  seq       bigserial PRIMARY KEY,
  at        timestamptz NOT NULL DEFAULT clock_timestamp(),
  actor     text NOT NULL,
  action    text NOT NULL,
  subject   text NOT NULL,
  detail    jsonb NOT NULL DEFAULT '{}',
  prev_hash bytea NOT NULL,
  hash      bytea NOT NULL UNIQUE
);

CREATE OR REPLACE FUNCTION audit_append(p_actor text, p_action text, p_subject text, p_detail jsonb)
RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE prev bytea; ts timestamptz := clock_timestamp(); new_seq bigint;
BEGIN
  PERFORM pg_advisory_xact_lock(7243001);  -- one writer at a time keeps the chain linear
  SELECT hash INTO prev FROM audit_log ORDER BY seq DESC LIMIT 1;
  prev := coalesce(prev, '\x00'::bytea);
  INSERT INTO audit_log (at, actor, action, subject, detail, prev_hash, hash)
  VALUES (ts, p_actor, p_action, p_subject, p_detail, prev,
          sha256(prev || convert_to(concat_ws('|', (extract(epoch FROM ts) * 1000000)::bigint::text, p_actor, p_action, p_subject, p_detail::text), 'UTF8')))
  RETURNING seq INTO new_seq;
  RETURN new_seq;
END $$;

-- Recomputes the chain; returns the first broken seq, or NULL if intact.
CREATE OR REPLACE FUNCTION audit_verify() RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE r record; prev bytea := '\x00'::bytea;
BEGIN
  FOR r IN SELECT * FROM audit_log ORDER BY seq LOOP
    IF r.prev_hash <> prev OR r.hash <> sha256(prev || convert_to(concat_ws('|', (extract(epoch FROM r.at) * 1000000)::bigint::text, r.actor, r.action, r.subject, r.detail::text), 'UTF8')) THEN
      RETURN r.seq;
    END IF;
    prev := r.hash;
  END LOOP;
  RETURN NULL;
END $$;

-- The application role may append and read, never rewrite history.
DO $$ BEGIN CREATE ROLE hub_app LOGIN PASSWORD 'hub-app-lab-only'; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON inbox, subscriptions, deliveries, dead_letters, commands TO hub_app;
GRANT SELECT, INSERT ON audit_log TO hub_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO hub_app;
GRANT EXECUTE ON FUNCTION audit_append(text, text, text, jsonb), audit_verify() TO hub_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM hub_app;
