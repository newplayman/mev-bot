-- Migration 0004: Add opportunity quote samples table subordinate to opportunity windows
CREATE TABLE IF NOT EXISTS opportunity_quote_samples (
    sample_id TEXT PRIMARY KEY,
    window_id TEXT NOT NULL REFERENCES opportunity_windows(window_id),
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    route_hash TEXT NOT NULL,
    block_number INTEGER NOT NULL,
    input_amount_raw TEXT NOT NULL,
    output_amount_raw TEXT NOT NULL,
    cost_micro_units INTEGER,
    net_profit_raw TEXT,
    anchor_id TEXT,
    anchor_hash TEXT,
    state_time_ms INTEGER,
    evidence_status TEXT NOT NULL,
    created_at_ms INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS quote_samples_window_idx ON opportunity_quote_samples(window_id);
CREATE INDEX IF NOT EXISTS quote_samples_run_idx ON opportunity_quote_samples(run_id);
