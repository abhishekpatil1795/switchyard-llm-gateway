-- Run once as the database administrator before starting the hosted gateway.
BEGIN;
CREATE ROLE switchyard_app LOGIN NOINHERIT CONNECTION LIMIT 12;
CREATE SCHEMA switchyard;
REVOKE ALL ON SCHEMA switchyard FROM PUBLIC;
GRANT USAGE ON SCHEMA switchyard TO switchyard_app;
ALTER ROLE switchyard_app SET search_path = switchyard;

SET LOCAL search_path = switchyard;
CREATE TABLE IF NOT EXISTS accounts (
 opening_tokens bigint NOT NULL DEFAULT 0 CHECK (opening_tokens>=0),
 team text PRIMARY KEY, spent bigint NOT NULL DEFAULT 0 CHECK(spent>=0),
 held bigint NOT NULL DEFAULT 0 CHECK(held>=0)
);
CREATE TABLE IF NOT EXISTS requests (
 id uuid PRIMARY KEY, team text REFERENCES accounts, created_at timestamptz DEFAULT now(),
 reserved bigint NOT NULL, status text DEFAULT 'pending', provider text,
 prompt bigint, completion bigint, cost bigint, charged bigint
);
CREATE INDEX IF NOT EXISTS requests_team ON requests(team);

ALTER TABLE accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY gateway_accounts ON accounts FOR ALL TO switchyard_app
  USING (true) WITH CHECK (true);
CREATE POLICY gateway_requests ON requests FOR ALL TO switchyard_app
  USING (true) WITH CHECK (true);
REVOKE ALL ON accounts, requests FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON requests TO switchyard_app;
GRANT SELECT, INSERT, UPDATE (spent, held) ON accounts TO switchyard_app;
COMMIT;
