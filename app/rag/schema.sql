-- Multi-report store. Run by scripts/setup_rag.py as the owner; safe to run again.
-- {dim} = EMBED_DIM. The bot connects as {role}, which cannot bypass row-level security.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS patients (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  phone_hash text NOT NULL,
  person_key text NOT NULL DEFAULT '',          -- a family phone has one row per person
  name text, age numeric, sex text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (phone_hash, person_key));

CREATE TABLE IF NOT EXISTS reports (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  patient_id bigint NOT NULL REFERENCES patients ON DELETE CASCADE,
  external_id text NOT NULL,                    -- report_id used by the rest of the bot
  report_date date NOT NULL,
  lab_name text,
  file_hash text NOT NULL,
  status text NOT NULL DEFAULT 'PROCESSING' CHECK (status IN ('PROCESSING', 'READY', 'FAILED')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (patient_id, file_hash),               -- per patient: a global UNIQUE would reveal other patients' files
  UNIQUE (patient_id, external_id));

CREATE TABLE IF NOT EXISTS test_results (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  report_id bigint NOT NULL REFERENCES reports ON DELETE CASCADE,
  patient_id bigint NOT NULL REFERENCES patients ON DELETE CASCADE,
  report_date date NOT NULL,
  code text NOT NULL, name text NOT NULL, value text NOT NULL, unit text NOT NULL DEFAULT '',
  ref_low numeric, ref_high numeric, ref_text text NOT NULL DEFAULT '',
  flag text NOT NULL CHECK (flag IN ('low', 'normal', 'high', 'unknown')),
  section text NOT NULL DEFAULT '', page int, uncertain boolean NOT NULL DEFAULT false);

CREATE TABLE IF NOT EXISTS report_chunks (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  patient_id bigint NOT NULL REFERENCES patients ON DELETE CASCADE,
  report_id bigint NOT NULL REFERENCES reports ON DELETE CASCADE,
  report_date date NOT NULL,
  kind text NOT NULL CHECK (kind IN ('row', 'note')),
  section text NOT NULL DEFAULT '', page int, chunk_index int NOT NULL,
  content text NOT NULL,
  embedding vector({dim}) NOT NULL, embed_model text NOT NULL, embed_dim int NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED);

CREATE INDEX IF NOT EXISTS chunks_embedding ON report_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_tsv ON report_chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_patient ON report_chunks (patient_id);
CREATE INDEX IF NOT EXISTS results_history ON test_results (patient_id, code, report_date DESC);
CREATE INDEX IF NOT EXISTS results_report ON test_results (report_id);

-- Row-Level Security: every transaction names one phone hash / patient id; nothing else is visible.
ALTER TABLE patients ENABLE ROW LEVEL SECURITY;       ALTER TABLE patients FORCE ROW LEVEL SECURITY;
ALTER TABLE reports ENABLE ROW LEVEL SECURITY;        ALTER TABLE reports FORCE ROW LEVEL SECURITY;
ALTER TABLE test_results ENABLE ROW LEVEL SECURITY;   ALTER TABLE test_results FORCE ROW LEVEL SECURITY;
ALTER TABLE report_chunks ENABLE ROW LEVEL SECURITY;  ALTER TABLE report_chunks FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS own ON patients;
DROP POLICY IF EXISTS own ON reports;
DROP POLICY IF EXISTS own ON test_results;
DROP POLICY IF EXISTS own ON report_chunks;
CREATE POLICY own ON patients USING (phone_hash = current_setting('app.phone_hash', true));
CREATE POLICY own ON reports USING (patient_id = nullif(current_setting('app.patient_id', true), '')::bigint);
CREATE POLICY own ON test_results USING (patient_id = nullif(current_setting('app.patient_id', true), '')::bigint);
CREATE POLICY own ON report_chunks USING (patient_id = nullif(current_setting('app.patient_id', true), '')::bigint);

-- The daily retention job is the only thing that works across patients, and it can only delete old rows.
CREATE OR REPLACE FUNCTION purge_old_reports(cutoff timestamptz) RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE n int;
BEGIN
  DELETE FROM reports WHERE created_at < cutoff;
  GET DIAGNOSTICS n = ROW_COUNT;
  DELETE FROM patients p WHERE p.created_at < cutoff AND NOT EXISTS (SELECT 1 FROM reports r WHERE r.patient_id = p.id);
  RETURN n;
END $$;
REVOKE ALL ON FUNCTION purge_old_reports(timestamptz) FROM PUBLIC;

GRANT USAGE ON SCHEMA public TO {role};
GRANT SELECT, INSERT, UPDATE, DELETE ON patients, reports, test_results, report_chunks TO {role};
GRANT EXECUTE ON FUNCTION purge_old_reports(timestamptz) TO {role};
