-- Migration 0003: Add immutable database metadata mode binding, opportunity windows, scoped snapshots, and capital event token identity
CREATE TABLE IF NOT EXISTS database_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS opportunity_windows (
    window_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    route_hash TEXT NOT NULL,
    start_block INTEGER NOT NULL,
    end_block INTEGER NOT NULL,
    first_seen_at_ms INTEGER NOT NULL,
    last_seen_at_ms INTEGER NOT NULL,
    sample_count INTEGER NOT NULL DEFAULT 1,
    UNIQUE(run_id, route_hash)
);

CREATE TABLE IF NOT EXISTS scoped_dashboard_snapshots (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    data_kind TEXT NOT NULL CHECK(data_kind IN ('DEMO_SYNTHETIC','OBSERVATION')),
    created_at_ms INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(run_id, data_kind)
);

ALTER TABLE capital_events ADD COLUMN base_token_address TEXT;

CREATE INDEX IF NOT EXISTS capital_events_run_token_time ON capital_events(run_id, base_token_address, selected_at_ms);
CREATE INDEX IF NOT EXISTS episodes_run_idx ON episodes(run_id);
