-- COS Memory の DB（1 つの版だけ。版は schema.py の SCHEMA_VERSION で meta.schema_version に入る）

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- 会話 ------------------------------------------------------------------------------------

CREATE TABLE logs (
  log_id     TEXT PRIMARY KEY,                  -- session:<agent>:<セッション ID>
  agent      TEXT NOT NULL,
  project    TEXT,                              -- memory.toml の [[projects]] id 一致しなければ NULL
  title      TEXT,
  cwd        TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  total      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE chat_sources (
  log_id      TEXT NOT NULL REFERENCES logs(log_id),
  source_id   TEXT NOT NULL,                    -- <agent>:sha256(絶対パス)[:24]
  source_path TEXT NOT NULL,
  fingerprint TEXT,
  PRIMARY KEY (log_id, source_id)
);

CREATE TABLE message_bodies (body_id TEXT PRIMARY KEY, body TEXT NOT NULL);  -- 秘匿化済みの本文

CREATE TABLE messages (
  log_id          TEXT NOT NULL REFERENCES logs(log_id),
  seq             INTEGER NOT NULL,
  kind            TEXT NOT NULL,
  occurred_at     TEXT,
  source_id       TEXT NOT NULL,
  source_position TEXT NOT NULL,
  source_uid      TEXT NOT NULL,
  body_id         TEXT NOT NULL REFERENCES message_bodies(body_id),
  byte_len        INTEGER NOT NULL,
  PRIMARY KEY (log_id, seq),
  UNIQUE (log_id, source_id, source_uid)
);
CREATE INDEX messages_by_body ON messages (body_id);

-- 会話どうしの参照（委任・返却）
CREATE TABLE refs (
  source_log_id TEXT NOT NULL,
  source_seq    INTEGER NOT NULL,
  target_log_id TEXT,
  state         TEXT NOT NULL CHECK (state IN ('linked','unlinked')),
  ref_type      TEXT NOT NULL,
  candidate     TEXT,
  PRIMARY KEY (source_log_id, source_seq, target_log_id, ref_type)
);
CREATE INDEX refs_by_target ON refs (target_log_id);

CREATE TABLE chat_ref_evidence (
  source_log_id TEXT NOT NULL,
  source_seq    INTEGER NOT NULL,
  ref_type      TEXT NOT NULL,
  candidate     TEXT NOT NULL,
  origin        TEXT NOT NULL CHECK (origin IN ('target','sender','unknown')),
  PRIMARY KEY (source_log_id, source_seq, ref_type, candidate)
);

-- 取り込みの途中経過と 変わっていないログを読み飛ばすための控え（消えても次の sync で作り直される）
CREATE TABLE chat_source_sessions (source_key TEXT NOT NULL, log_id TEXT NOT NULL, PRIMARY KEY (source_key, log_id));
CREATE TABLE chat_source_inventory (source_key TEXT PRIMARY KEY, signature TEXT NOT NULL);
CREATE TABLE chat_source_resume (
  source_key  TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL,
  row_index   INTEGER NOT NULL CHECK (row_index >= 0),
  prefix_hash TEXT NOT NULL
);
CREATE TABLE chat_source_sync_cache (
  source_key      TEXT PRIMARY KEY,
  source_id       TEXT NOT NULL,
  agent           TEXT NOT NULL,
  st_dev          INTEGER NOT NULL,
  st_ino          INTEGER NOT NULL,
  st_size         INTEGER NOT NULL,
  st_mtime_ns     INTEGER NOT NULL,
  st_ctime_ns     INTEGER NOT NULL,
  checked_at_ns   INTEGER NOT NULL,
  fingerprint     TEXT NOT NULL,
  context_hash    TEXT NOT NULL,
  aux_signature   TEXT NOT NULL,
  antigravity_cwd TEXT,
  log_counts_json TEXT NOT NULL
);
CREATE TABLE chat_sync_cursor (cursor_id INTEGER PRIMARY KEY CHECK (cursor_id = 1), source_key TEXT NOT NULL);

-- 二分木の view と要約 -----------------------------------------------------------------------

CREATE TABLE chat_nodes (
  log_id     TEXT NOT NULL REFERENCES logs(log_id),
  level      INTEGER NOT NULL,
  node_index INTEGER NOT NULL,
  text       TEXT NOT NULL,
  method     TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (log_id, level, node_index)
);
CREATE TABLE chat_views (
  log_id     TEXT NOT NULL REFERENCES logs(log_id),
  budget     INTEGER NOT NULL,
  total      INTEGER NOT NULL,
  nodes      TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (log_id, budget)
);
CREATE TABLE chat_summary_usage (usage_date TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0);
CREATE TABLE chat_summary_estimated_usage (usage_date TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0);
CREATE TABLE chat_summary_attempts (
  attempt_id      INTEGER PRIMARY KEY,
  usage_date      TEXT NOT NULL,
  scope           TEXT NOT NULL,
  scope_id        TEXT NOT NULL,
  interval_start  INTEGER,
  interval_end    INTEGER,
  outcome         TEXT NOT NULL,
  failure_kind    TEXT NOT NULL,
  usage_state     TEXT NOT NULL,
  input_tokens    INTEGER,
  output_tokens   INTEGER,
  reserved_tokens INTEGER NOT NULL
);

-- 学習（learn）-----------------------------------------------------------------------------

CREATE TABLE chat_triage_candidates (
  candidate_id     TEXT PRIMARY KEY,
  log_id           TEXT NOT NULL,
  agent            TEXT NOT NULL,
  source_id        TEXT NOT NULL,
  generation       INTEGER NOT NULL,            -- 常に 0（candidate_id の材料）
  start_seq        INTEGER NOT NULL,
  end_seq          INTEGER NOT NULL,
  message_ids_json TEXT NOT NULL,
  message_ids_hash TEXT NOT NULL,
  UNIQUE (log_id, source_id, generation, message_ids_hash),
  CHECK (start_seq <= end_seq)
);
CREATE TABLE chat_candidate_nodes (
  candidate_id TEXT NOT NULL,
  message_hash TEXT NOT NULL,
  level        INTEGER NOT NULL,
  node_index   INTEGER NOT NULL,
  text         TEXT NOT NULL,
  method       TEXT NOT NULL,
  PRIMARY KEY (candidate_id, message_hash, level, node_index)
);
CREATE TABLE chat_candidate_views (
  candidate_id        TEXT PRIMARY KEY,
  message_ids_hash    TEXT NOT NULL,
  rendered_view_hash  TEXT NOT NULL,
  source_content_hash TEXT NOT NULL
);
CREATE TABLE chat_learn_jobs (
  job_id     INTEGER PRIMARY KEY,
  log_id     TEXT NOT NULL,
  start_seq  INTEGER NOT NULL,
  end_seq    INTEGER NOT NULL,
  state      TEXT NOT NULL,
  result     TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (log_id, start_seq, end_seq),
  CHECK (start_seq <= end_seq)
);
CREATE TABLE chat_learn_proposals (
  proposal_id    TEXT PRIMARY KEY,
  job_id         INTEGER NOT NULL REFERENCES chat_learn_jobs(job_id),
  knowledge_id   TEXT,
  version        INTEGER,
  scope          TEXT NOT NULL,
  summary        TEXT NOT NULL,
  candidate_text TEXT NOT NULL,
  state          TEXT NOT NULL,
  created_at     TEXT NOT NULL
);
CREATE TABLE audit_metrics (
  metric_id     INTEGER PRIMARY KEY,
  job_kind      TEXT NOT NULL,
  job_ref       TEXT,
  input_tokens  INTEGER,
  output_tokens INTEGER,
  retries       INTEGER,
  elapsed_ms    INTEGER,
  cpu_ms        INTEGER,
  recorded_at   TEXT NOT NULL
);

-- 再試行（cos learn --requeue）。証拠の行は書き換えも削除もしない
CREATE TABLE chat_retry_requests (
  request_id          INTEGER PRIMARY KEY,
  job_id              INTEGER NOT NULL REFERENCES chat_learn_jobs(job_id),
  metric_id           INTEGER NOT NULL REFERENCES audit_metrics(metric_id),
  outcome             TEXT NOT NULL,
  source_binding      TEXT NOT NULL,
  source_identity     TEXT NOT NULL,
  failed_time_unknown INTEGER NOT NULL,
  requested_at        TEXT NOT NULL,
  state               TEXT NOT NULL DEFAULT 'pending',
  UNIQUE (job_id, metric_id),
  UNIQUE (source_identity, metric_id),
  CHECK (state IN ('pending','completed'))
);
CREATE UNIQUE INDEX chat_retry_one_pending ON chat_retry_requests (source_identity) WHERE state = 'pending';
CREATE TABLE chat_retry_attempts (
  attempt_id  INTEGER PRIMARY KEY,
  request_id  INTEGER NOT NULL REFERENCES chat_retry_requests(request_id),
  outcome     TEXT NOT NULL,
  result      TEXT,
  recorded_at TEXT NOT NULL
);
CREATE TABLE chat_retry_evidence (
  request_id    INTEGER PRIMARY KEY REFERENCES chat_retry_requests(request_id),
  snapshot_json TEXT NOT NULL
);
CREATE TRIGGER chat_retry_evidence_no_update BEFORE UPDATE ON chat_retry_evidence
BEGIN SELECT RAISE(ABORT, 'retry evidence is immutable'); END;
CREATE TRIGGER chat_retry_evidence_no_delete BEFORE DELETE ON chat_retry_evidence
BEGIN SELECT RAISE(ABORT, 'retry evidence is immutable'); END;
CREATE TABLE chat_candidate_execution_evidence (
  metric_id      INTEGER PRIMARY KEY REFERENCES audit_metrics(metric_id),
  job_id         INTEGER NOT NULL REFERENCES chat_learn_jobs(job_id),
  source_binding TEXT NOT NULL,
  snapshot_json  TEXT NOT NULL
);
CREATE TRIGGER chat_candidate_evidence_no_update BEFORE UPDATE ON chat_candidate_execution_evidence
BEGIN SELECT RAISE(ABORT, 'candidate evidence is immutable'); END;
CREATE TRIGGER chat_candidate_evidence_no_delete BEFORE DELETE ON chat_candidate_execution_evidence
BEGIN SELECT RAISE(ABORT, 'candidate evidence is immutable'); END;

-- 知識 ------------------------------------------------------------------------------------

CREATE TABLE memory_entries (
  memory_id  TEXT NOT NULL,
  version    INTEGER NOT NULL,
  scope      TEXT NOT NULL,
  statement  TEXT NOT NULL,                     -- 300 文字以内
  status     TEXT NOT NULL CHECK (status IN ('published','superseded','revoked')),
  created_at TEXT NOT NULL,
  PRIMARY KEY (memory_id, version)
);
CREATE TABLE skills (
  skill_id  TEXT PRIMARY KEY,
  name      TEXT NOT NULL,
  scope     TEXT NOT NULL,
  protected INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE skill_versions (
  skill_id     TEXT NOT NULL REFERENCES skills,
  version      INTEGER NOT NULL,
  content      TEXT NOT NULL,                   -- SKILL.md 全文
  content_hash TEXT NOT NULL,
  status       TEXT NOT NULL CHECK (status IN ('published','superseded','revoked')),
  created_at   TEXT NOT NULL,
  PRIMARY KEY (skill_id, version)
);
-- 版ごとの作られ方（手動 / 自動）
CREATE TABLE knowledge_origins (
  knowledge_id TEXT NOT NULL,
  version      INTEGER NOT NULL,
  origin       TEXT NOT NULL CHECK (origin IN ('manual','auto')),
  author       TEXT NOT NULL,
  note         TEXT,
  created_at   TEXT NOT NULL,
  provider     TEXT,
  model        TEXT,
  effort       TEXT,
  PRIMARY KEY (knowledge_id, version)
);
-- 出所の会話の範囲（連続した範囲）と 範囲だけでは表せない出所の控え（メッセージ ID の並び）
CREATE TABLE chat_knowledge_origins (
  knowledge_id TEXT NOT NULL,
  version      INTEGER NOT NULL,
  log_id       TEXT NOT NULL,
  start_seq    INTEGER NOT NULL,
  end_seq      INTEGER NOT NULL,
  PRIMARY KEY (knowledge_id, version, log_id, start_seq, end_seq),
  CHECK (start_seq <= end_seq)
);
CREATE TABLE chat_origin_history (
  history_id       INTEGER PRIMARY KEY,
  knowledge_id     TEXT NOT NULL,
  version          INTEGER NOT NULL,
  log_id           TEXT NOT NULL,
  start_seq        INTEGER NOT NULL,
  end_seq          INTEGER NOT NULL,
  reason           TEXT NOT NULL,
  message_ids_json TEXT NOT NULL,
  message_ids_hash TEXT NOT NULL,
  recorded_at      TEXT NOT NULL,
  UNIQUE (knowledge_id, version, log_id, start_seq, end_seq, reason, message_ids_hash)
);
-- 公開と取り消しの記録
CREATE TABLE approvals (
  approval_id  INTEGER PRIMARY KEY,
  action       TEXT NOT NULL CHECK (action IN ('approve','revoke')),
  knowledge_id TEXT NOT NULL,
  from_version INTEGER,
  to_version   INTEGER,
  actor        TEXT NOT NULL,
  note         TEXT,
  decided_at   TEXT NOT NULL
);
