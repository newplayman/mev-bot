PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS quota_accounts (
    quota_id TEXT NOT NULL, period_id TEXT NOT NULL, unit_label TEXT NOT NULL,
    hard_cap_micro_units INTEGER NOT NULL CHECK(hard_cap_micro_units > 0),
    spent_micro_units INTEGER NOT NULL DEFAULT 0 CHECK(spent_micro_units >= 0),
    PRIMARY KEY(quota_id,period_id),
    CHECK(spent_micro_units <= hard_cap_micro_units)
);
CREATE TABLE IF NOT EXISTS rpc_attempts (
    id TEXT PRIMARY KEY, provider_id TEXT NOT NULL, quota_id TEXT NOT NULL,
    period_id TEXT NOT NULL, method TEXT NOT NULL, cost_micro_units INTEGER NOT NULL CHECK(cost_micro_units >= 0),
    sent_at_ms INTEGER NOT NULL, finished_at_ms INTEGER,
    status TEXT NOT NULL CHECK(status IN ('RESERVED','OK','FAILED','CHARGED_UNKNOWN')),
    error_code TEXT, response_bytes INTEGER,
    FOREIGN KEY(quota_id,period_id) REFERENCES quota_accounts(quota_id,period_id)
);
CREATE INDEX IF NOT EXISTS rpc_attempts_quota_time ON rpc_attempts(quota_id,period_id,sent_at_ms);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    data_kind TEXT NOT NULL CHECK(data_kind IN ('DEMO_SYNTHETIC','OBSERVATION')),
    status TEXT NOT NULL, started_at_ms INTEGER, stop_at_ms INTEGER,
    live_pnl TEXT CHECK(live_pnl IS NULL), config_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS providers (
    provider_id TEXT PRIMARY KEY, quota_id TEXT NOT NULL, rate_id TEXT NOT NULL,
    failure_domain TEXT NOT NULL, capability_status TEXT NOT NULL,
    measured_latency_ms INTEGER, rate_limit_events INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS state_anchors (
    anchor_id TEXT PRIMARY KEY, chain_id INTEGER NOT NULL CHECK(chain_id=4663),
    block_number INTEGER NOT NULL, block_hash TEXT NOT NULL,
    source_agreement TEXT NOT NULL, complete_prefix INTEGER NOT NULL CHECK(complete_prefix IN (0,1)),
    received_at_ms INTEGER NOT NULL, knowledge_ready_at_ms INTEGER NOT NULL,
    UNIQUE(chain_id,block_hash,anchor_id)
);
CREATE TABLE IF NOT EXISTS episodes (
    episode_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
    route_hash TEXT NOT NULL, base_token_address TEXT NOT NULL,
    amount_in_raw TEXT NOT NULL CHECK(length(amount_in_raw)>0 AND amount_in_raw NOT GLOB '*[^0-9]*'),
    evidence_grade TEXT NOT NULL CHECK(evidence_grade IN ('Q','E','A','UNSUPPORTED')),
    amount_out_raw TEXT, reason TEXT
);
CREATE TABLE IF NOT EXISTS curve_points (
    episode_id TEXT NOT NULL REFERENCES episodes(episode_id),
    view TEXT NOT NULL CHECK(view IN ('R','C')),
    horizon_ms INTEGER NOT NULL CHECK(horizon_ms IN (0,50,100,250,500,1000)),
    status TEXT NOT NULL, reason TEXT,
    profit_lower_raw TEXT, profit_upper_raw TEXT,
    PRIMARY KEY(episode_id,view,horizon_ms),
    CHECK(status!='UNKNOWN' OR (profit_lower_raw IS NULL AND profit_upper_raw IS NULL AND reason IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS capital_events (
    event_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
    episode_id TEXT NOT NULL REFERENCES episodes(episode_id),
    amount_in_raw TEXT NOT NULL, selected_at_ms INTEGER NOT NULL, release_at_ms INTEGER NOT NULL,
    scenario_only INTEGER NOT NULL CHECK(scenario_only=1),
    CHECK(release_at_ms > selected_at_ms)
);
CREATE TABLE IF NOT EXISTS evidence_files (
    evidence_id TEXT PRIMARY KEY, relative_path TEXT NOT NULL, sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK(bytes>=0), kind TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY, created_at_ms INTEGER NOT NULL, code TEXT NOT NULL, safe_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dashboard_snapshots (
    id INTEGER PRIMARY KEY CHECK(id=1), payload_json TEXT NOT NULL
);
