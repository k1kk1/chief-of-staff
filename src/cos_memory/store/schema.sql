-- ai-companion の基底スキーマ（詳細設計 §6）。schema_version = 1（ensure_schema が後続 migration を適用）
-- search_index（FTS5）は含めない：FTS5 の有無が未確認の環境（Pi）でも P1 を動かすため P2 の移行（migrate.py）で作成する（§6.2）

-- 6.1 収集 ----------------------------------------------------------------------

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- schema_version と projects_hash（設定の projects の指紋 §7.1 の再評価に使用）を保持

CREATE TABLE projects (
  project_id   TEXT PRIMARY KEY,
  paths_json   TEXT NOT NULL,                   -- 正規化済みの絶対パスの配列（§7.1）
  scope        TEXT NOT NULL CHECK (scope IN ('project','global')),
  created_at   TEXT NOT NULL
);

CREATE TABLE sessions (
  session_id        TEXT PRIMARY KEY,           -- 'sess:' + sha256(agent_kind|native_id)[:16]
  agent_kind        TEXT NOT NULL CHECK (agent_kind IN ('codex','claude_code')),
  native_session_id TEXT NOT NULL,              -- §7.1（取得できないソースは取り込まない）
  project_id        TEXT NOT NULL REFERENCES projects,  -- 最初に解決できた cwd で確定し 以後変えない（DD-05）
  cwd               TEXT,                       -- project の確定に使った cwd
  status            TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active','idle','ended','unknown')),
  herdr_pane_id     TEXT,                       -- 補助情報 永続キーにしない
  first_seen_at     TEXT NOT NULL,
  last_seen_at      TEXT NOT NULL,
  UNIQUE (agent_kind, native_session_id)
);

CREATE TABLE log_sources (
  source_id      TEXT PRIMARY KEY,              -- 'src:' + sha256(agent_kind|path)[:16]
  agent_kind     TEXT NOT NULL,
  path           TEXT NOT NULL UNIQUE,
  session_id     TEXT REFERENCES sessions,      -- 解決前（quarantined）は NULL
  format_version TEXT,
  availability   TEXT NOT NULL DEFAULT 'discovered'
                 CHECK (availability IN ('discovered','active','missing','rotated','reconciled','quarantined'))
);

CREATE TABLE watermarks (
  source_id          TEXT NOT NULL REFERENCES log_sources,
  generation         INTEGER NOT NULL,
  ino                TEXT NOT NULL,             -- st_ino 世代の判定に使う
  dev                TEXT,                      -- st_dev 補助 判定に使わない
  head_len           INTEGER NOT NULL,          -- min(4096, committed_offset)
  head_hash          TEXT NOT NULL,             -- 先頭 head_len バイトの sha256
  committed_offset   INTEGER NOT NULL,          -- 完全な行の末尾のバイト位置
  parser_version     TEXT NOT NULL,             -- この世代の events を作ったパーサの版（§7.4）
  updated_at         TEXT NOT NULL,
  PRIMARY KEY (source_id, generation)
);

CREATE TABLE events (
  event_id       TEXT PRIMARY KEY,              -- §7.3
  session_id     TEXT NOT NULL REFERENCES sessions,
  source_id      TEXT NOT NULL REFERENCES log_sources,
  generation     INTEGER NOT NULL,
  byte_start     INTEGER NOT NULL,
  byte_end       INTEGER NOT NULL,
  kind           TEXT NOT NULL,                 -- §7.2（未知の種別は events に入れず quarantine へ）
  occurred_at    TEXT,                          -- UTC の ISO 8601（例 2026-11-19T01:02:03.456Z）ログに無ければ NULL
  safe_payload   TEXT NOT NULL,                 -- JSON §7.2 の必須キー 秘匿化済み P1 は本文を切り詰め済み P2 はマスク済み
  redaction_hits INTEGER NOT NULL DEFAULT 0,
  schema_version TEXT NOT NULL,
  parser_version TEXT NOT NULL
);
CREATE INDEX events_session ON events (session_id, byte_start);

CREATE TABLE hints (                            -- herdr などからの合図（追記専用 ロック対象外 §7.3）
  hint_id     INTEGER PRIMARY KEY,
  origin      TEXT NOT NULL,                    -- 'herdr' / 'schedule' / 'manual'
  name        TEXT NOT NULL,                    -- 購読名のドット表記 例 pane.agent_status_changed（§11）
  detail      TEXT,                             -- JSON
  received_at TEXT NOT NULL,
  consumed_at TEXT
);

CREATE TABLE quarantine (
  item_id     INTEGER PRIMARY KEY,
  item_key    TEXT NOT NULL UNIQUE,             -- 'q:' + sha256(source_id|generation|byte_start|byte_end|reason)[:16] 同じ項目を再投入しない（ソース単位の隔離は generation・byte_start・byte_end を空にして作る）
  source_id   TEXT REFERENCES log_sources,
  generation  INTEGER,
  byte_start  INTEGER,                          -- ソース単位の隔離（unresolved_project）は NULL
  byte_end    INTEGER,                          -- ソース単位の隔離は 走査した位置（§7.1）
  reason      TEXT NOT NULL,                    -- unknown_format / parse_error / unresolved_project / oversize / orphan_exec / redaction_overflow
  safe_meta   TEXT,                             -- JSON 本文とパスを含めない（種別名・欠落したキー名・件数など）
  created_at  TEXT NOT NULL,
  resolved_at TEXT                              -- 再評価で解消した時刻 NULL は未解消（§7.4）
);

CREATE TABLE ingest_stats (                     -- 保存しないレコードの件数（§7.2）
  source_id      TEXT NOT NULL REFERENCES log_sources,
  generation     INTEGER NOT NULL,
  parser_version TEXT NOT NULL,
  name           TEXT NOT NULL,                 -- 元のレコードの種別名（例 response_item/reasoning・queue-operation）
  count          INTEGER NOT NULL,
  PRIMARY KEY (source_id, generation, parser_version, name)
);

-- 6.2 圧縮・レビュー（P2 で使う。search_index は P2 の移行で作成）---------------------------

CREATE TABLE log_templates (
  template_id        TEXT PRIMARY KEY,
  signature          TEXT NOT NULL UNIQUE,      -- 定型部分（可変部は <*>）
  example_safe       TEXT NOT NULL,
  occurrences        INTEGER NOT NULL,
  protected_variants TEXT NOT NULL DEFAULT '[]' -- JSON 例外名・エラーコードの差異
);

CREATE TABLE digests (
  digest_id      TEXT PRIMARY KEY,              -- 'digest:' + sha256(入力イベント範囲|policy_version)[:16]
  session_id     TEXT NOT NULL REFERENCES sessions,
  project_id     TEXT,
  first_event_id TEXT NOT NULL,
  last_event_id  TEXT NOT NULL,
  triage_score   REAL NOT NULL,
  triage_reasons TEXT NOT NULL,                 -- JSON 配列
  safe_digest    TEXT NOT NULL,                 -- JSON（基本設計 §6.3 の契約）
  policy_version TEXT NOT NULL,
  created_at     TEXT NOT NULL
);

CREATE TABLE review_jobs (
  job_id          INTEGER PRIMARY KEY,
  idempotency_key TEXT NOT NULL UNIQUE,         -- digest_id|policy_version|scope
  digest_id       TEXT NOT NULL REFERENCES digests,
  tier            TEXT NOT NULL CHECK (tier IN ('judge','review','merge')),
  priority        INTEGER NOT NULL,
  state           TEXT NOT NULL CHECK (state IN ('queued','leased','completed','retry_wait','quarantined')),
  attempt         INTEGER NOT NULL DEFAULT 0,
  lease_until     TEXT,
  next_attempt_at TEXT,
  result          TEXT,                         -- learn_none など
  error           TEXT,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);

CREATE TABLE audit_metrics (
  metric_id     INTEGER PRIMARY KEY,
  job_kind      TEXT NOT NULL,                  -- ingest / triage / review / project など
  job_ref       TEXT,
  input_tokens  INTEGER,
  output_tokens INTEGER,
  retries       INTEGER,
  elapsed_ms    INTEGER,
  cpu_ms        INTEGER,
  recorded_at   TEXT NOT NULL
);

-- 6.3 知識（P3 以降で使う）------------------------------------------------------------

CREATE TABLE knowledge_proposals (
  proposal_id    TEXT PRIMARY KEY,              -- 'proposal:' + sha256(job_key|action|target|text)[:16]
  job_id         INTEGER NOT NULL REFERENCES review_jobs,
  type           TEXT NOT NULL CHECK (type IN ('memory','skill_new','skill_patch')),
  target_id      TEXT,                          -- 既存の memory_id / skill_id
  base_version   INTEGER,
  scope          TEXT NOT NULL,                 -- project_id または 'global'
  summary        TEXT NOT NULL,
  candidate_text TEXT NOT NULL,                 -- Memory の文 または SKILL.md 全文
  evidence_json  TEXT NOT NULL,                 -- digest_id と evidence_refs
  uncertainties  TEXT NOT NULL DEFAULT '[]',
  state          TEXT NOT NULL CHECK (state IN ('draft','pending_approval','approved','rejected','conflict')),
  created_at     TEXT NOT NULL
);

-- Separate classification preserves the legacy proposal state CHECK and history.
CREATE TABLE knowledge_quarantine (
  proposal_id TEXT PRIMARY KEY REFERENCES knowledge_proposals(proposal_id),
  reason TEXT NOT NULL,
  quarantined_at TEXT NOT NULL
);

CREATE TABLE memory_entries (
  memory_id  TEXT NOT NULL,
  version    INTEGER NOT NULL,
  scope      TEXT NOT NULL,
  statement  TEXT NOT NULL,                     -- 300 文字以内
  status     TEXT NOT NULL CHECK (status IN ('published','superseded','revoked')),
  created_at TEXT NOT NULL,
  PRIMARY KEY (memory_id, version)
);

-- 知識の版ごとの由来（手動 / 自動）。memory_entries の列を増やさないための別表。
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

CREATE TABLE skills (
  skill_id  TEXT PRIMARY KEY,
  name      TEXT NOT NULL,
  scope     TEXT NOT NULL,
  protected INTEGER NOT NULL DEFAULT 0,
  last_used_at TEXT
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

CREATE TABLE approvals (
  approval_id  INTEGER PRIMARY KEY,
  proposal_id  TEXT REFERENCES knowledge_proposals,
  action       TEXT NOT NULL CHECK (action IN ('approve','reject','rollback','revoke')),
  knowledge_id TEXT NOT NULL,
  from_version INTEGER,
  to_version   INTEGER,
  actor        TEXT NOT NULL,                   -- OS のユーザー名
  note         TEXT,
  decided_at   TEXT NOT NULL
);

CREATE TABLE knowledge_tombstones (
  knowledge_id TEXT PRIMARY KEY,
  deleted_at TEXT NOT NULL,
  reason TEXT NOT NULL
);

-- Retained knowledge excluded from use; entries are immutable and block republishing.
CREATE TABLE knowledge_exclusions (
  knowledge_id TEXT PRIMARY KEY,
  actor TEXT NOT NULL,
  reason TEXT NOT NULL,
  excluded_at TEXT NOT NULL
);

CREATE TABLE provenance (
  knowledge_id  TEXT NOT NULL,
  version       INTEGER NOT NULL,
  digest_id     TEXT NOT NULL REFERENCES digests,
  evidence_kind TEXT NOT NULL,                  -- correction / error_resolved など
  PRIMARY KEY (knowledge_id, version, digest_id)
);

CREATE TABLE projections (
  target_id          TEXT PRIMARY KEY,          -- project_id|agent_kind
  project_id         TEXT NOT NULL,
  agent_kind         TEXT NOT NULL,
  knowledge_revision INTEGER NOT NULL,          -- 対象 knowledge の公開版番号
  content_hash       TEXT NOT NULL,
  state              TEXT NOT NULL CHECK (state IN ('planned','built','installed','failed')),
  applied_at         TEXT
);
