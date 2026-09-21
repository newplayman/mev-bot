-- Migration 0005: Opportunity window lifecycle, persisted capital scenarios, actual state time, and append-only evidence integrity

-- Fail-closed integrity check: reject legacy databases with nonempty opportunity_windows, curve_points, or capital_events.
-- Old rows lack sequence numbers, lifecycle transitions, actual state times, or capital scenario associations; lossy reconstruction is prohibited.
-- Operators must rebuild the database from deterministic replay/raw feed export.
CREATE TEMP TABLE IF NOT EXISTS _migration_legacy_check (check_id INTEGER PRIMARY KEY);

DROP TRIGGER IF EXISTS _trg_check_legacy_data;
CREATE TEMP TRIGGER _trg_check_legacy_data
BEFORE INSERT ON _migration_legacy_check
BEGIN
    SELECT CASE
        WHEN EXISTS (SELECT 1 FROM opportunity_windows LIMIT 1)
        THEN RAISE(ABORT, 'CANNOT_UPGRADE_NONEMPTY_LEGACY_OPPORTUNITY_WINDOWS_REBUILD_REQUIRED')
        WHEN EXISTS (SELECT 1 FROM curve_points LIMIT 1)
        THEN RAISE(ABORT, 'CANNOT_UPGRADE_NONEMPTY_LEGACY_CURVE_POINTS_REBUILD_REQUIRED')
        WHEN EXISTS (SELECT 1 FROM capital_events LIMIT 1)
        THEN RAISE(ABORT, 'CANNOT_UPGRADE_NONEMPTY_LEGACY_CAPITAL_EVENTS_REBUILD_REQUIRED')
    END;
END;

INSERT INTO _migration_legacy_check VALUES (1);
DROP TRIGGER IF EXISTS _trg_check_legacy_data;
DROP TABLE IF EXISTS _migration_legacy_check;

ALTER TABLE curve_points ADD COLUMN actual_state_time_ms INTEGER;

CREATE TABLE IF NOT EXISTS capital_scenarios (
    scenario_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    base_token_address TEXT NOT NULL,
    initial_capital_raw TEXT NOT NULL,
    lock_model TEXT NOT NULL,
    turnover_total REAL,
    turnover_per_day REAL,
    capital_utilization_amount_time REAL,
    time_idle_no_position_ms INTEGER,
    scheduled_count INTEGER NOT NULL DEFAULT 0,
    completed_count INTEGER NOT NULL DEFAULT 0,
    unfinished_count INTEGER NOT NULL DEFAULT 0,
    right_censored_count INTEGER NOT NULL DEFAULT 0,
    unfinished_amount_raw TEXT,
    completed_input_raw TEXT,
    conflict_count INTEGER NOT NULL DEFAULT 0,
    observed_ms INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('VALID', 'CENSORED', 'INCOMPLETE')),
    UNIQUE(run_id, base_token_address, initial_capital_raw, lock_model)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_capital_scenarios_tier ON capital_scenarios(run_id, base_token_address, initial_capital_raw, lock_model);

ALTER TABLE capital_events ADD COLUMN scenario_id TEXT REFERENCES capital_scenarios(scenario_id);
CREATE INDEX IF NOT EXISTS capital_events_scenario_idx ON capital_events(scenario_id);

-- Legacy tables verified empty: drop and create new lifecycle-enabled schema directly
DROP TABLE opportunity_quote_samples;
DROP TABLE opportunity_windows;

CREATE TABLE opportunity_windows (
    window_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    route_hash TEXT NOT NULL,
    window_seq INTEGER NOT NULL DEFAULT 1 CHECK(window_seq >= 1),
    start_block INTEGER NOT NULL,
    end_block INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN', 'CLOSED')),
    first_seen_at_ms INTEGER NOT NULL,
    last_seen_at_ms INTEGER NOT NULL,
    sample_count INTEGER NOT NULL DEFAULT 1 CHECK(sample_count >= 1),
    close_block INTEGER,
    closed_at_ms INTEGER,
    close_reason TEXT,
    CHECK(start_block <= end_block),
    CHECK(first_seen_at_ms <= last_seen_at_ms),
    CHECK(
        (status = 'OPEN' AND close_block IS NULL AND closed_at_ms IS NULL AND close_reason IS NULL)
        OR
        (status = 'CLOSED' AND close_block IS NOT NULL AND closed_at_ms IS NOT NULL AND close_reason IS NOT NULL)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_open_opportunity_window ON opportunity_windows(run_id, route_hash) WHERE status = 'OPEN';
CREATE UNIQUE INDEX IF NOT EXISTS uq_opportunity_window_seq ON opportunity_windows(run_id, route_hash, window_seq);

CREATE TABLE opportunity_quote_samples (
    sample_id TEXT PRIMARY KEY,
    window_id TEXT REFERENCES opportunity_windows(window_id),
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

-- P1-1: Durable append-only opportunity observation ledger
-- NOTE ON RAW DIRECT-SQL LIMITATION:
-- SQLite triggers enforce append-only immutability (blocking UPDATE and DELETE).
-- However, direct-SQL raw INSERT cannot recompute or verify the Rust canonical SHA-256 evidence digest,
-- as SQLite lacks application-level canonical JSON/array serialization and hashing.
-- Full cryptographic digest verification and canonical permutation ordering are enforced in the Rust application layer (Store::process_opportunity_observation).
-- Direct SQL callers must not assume cryptographic digest verification occurs at the SQLite engine level.
CREATE TABLE IF NOT EXISTS opportunity_observation_ledger (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    route_hash TEXT NOT NULL,
    block_number INTEGER NOT NULL,
    observed_at_ms INTEGER NOT NULL,
    classification TEXT NOT NULL CHECK(classification IN ('POSITIVE', 'COMPLETE_NONPOSITIVE', 'INCOMPLETE')),
    evidence_digest TEXT NOT NULL,
    PRIMARY KEY (run_id, route_hash, block_number)
);

CREATE TRIGGER IF NOT EXISTS trg_prevent_update_opportunity_observation_ledger
BEFORE UPDATE ON opportunity_observation_ledger
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_opportunity_observation_ledger
BEFORE DELETE ON opportunity_observation_ledger
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_ECONOMIC_EVIDENCE');
END;

-- P2: Quote sample anchor integrity trigger ensuring valid, matching state anchor
CREATE TRIGGER IF NOT EXISTS trg_validate_quote_sample_anchor
BEFORE INSERT ON opportunity_quote_samples
FOR EACH ROW
BEGIN
    SELECT CASE
        WHEN NEW.anchor_id IS NULL OR length(trim(NEW.anchor_id)) = 0
            OR NEW.anchor_hash IS NULL OR length(trim(NEW.anchor_hash)) = 0
        THEN RAISE(ABORT, 'UNVERIFIED_STATE_ANCHOR')

        WHEN NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
              AND a.block_hash = NEW.anchor_hash
        ) THEN RAISE(ABORT, 'UNVERIFIED_STATE_ANCHOR')
    END;
END;

-- P1-2: Composite window consistency trigger to ensure quote sample belongs to window's run_id and route_hash
CREATE TRIGGER IF NOT EXISTS trg_validate_quote_sample_window_match
BEFORE INSERT ON opportunity_quote_samples
FOR EACH ROW
WHEN NEW.window_id IS NOT NULL
BEGIN
    SELECT CASE
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_windows w
            WHERE w.window_id = NEW.window_id
              AND w.run_id = NEW.run_id
              AND w.route_hash = NEW.route_hash
        ) THEN RAISE(ABORT, 'QUOTE_SAMPLE_WINDOW_MISMATCH')
    END;
END;

-- P1-2: Scenario-bound capital event consistency trigger to ensure event matches scenario and episode scope
CREATE TRIGGER IF NOT EXISTS trg_validate_capital_event_scenario_match
BEFORE INSERT ON capital_events
FOR EACH ROW
BEGIN
    SELECT CASE
        WHEN NEW.scenario_id IS NULL OR length(trim(NEW.scenario_id)) = 0
        THEN RAISE(ABORT, 'CAPITAL_EVENT_SCENARIO_REQUIRED')

        WHEN NEW.base_token_address IS NULL OR length(trim(NEW.base_token_address)) = 0
        THEN RAISE(ABORT, 'CAPITAL_EVENT_SCENARIO_MISMATCH')

        WHEN NOT EXISTS (
            SELECT 1 FROM capital_scenarios s
            WHERE s.scenario_id = NEW.scenario_id
              AND s.run_id = NEW.run_id
              AND s.base_token_address = NEW.base_token_address
        ) THEN RAISE(ABORT, 'CAPITAL_EVENT_SCENARIO_MISMATCH')

        WHEN NOT EXISTS (
            SELECT 1 FROM episodes e
            WHERE e.episode_id = NEW.episode_id
              AND e.run_id = NEW.run_id
              AND e.base_token_address = NEW.base_token_address
        ) THEN RAISE(ABORT, 'CAPITAL_EVENT_SCENARIO_MISMATCH')
    END;
END;

-- Integrity triggers to prevent modification/deletion of immutable economic evidence
CREATE TRIGGER IF NOT EXISTS trg_prevent_update_state_anchors
BEFORE UPDATE ON state_anchors
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_state_anchors
BEFORE DELETE ON state_anchors
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_update_episodes
BEFORE UPDATE ON episodes
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_episodes
BEFORE DELETE ON episodes
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_update_curve_points
BEFORE UPDATE ON curve_points
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_curve_points
BEFORE DELETE ON curve_points
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_update_quote_samples
BEFORE UPDATE ON opportunity_quote_samples
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_quote_samples
BEFORE DELETE ON opportunity_quote_samples
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_update_capital_events
BEFORE UPDATE ON capital_events
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_capital_events
BEFORE DELETE ON capital_events
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_update_capital_scenarios
BEFORE UPDATE ON capital_scenarios
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_capital_scenarios
BEFORE DELETE ON capital_scenarios
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_ECONOMIC_EVIDENCE');
END;

-- P1-5: Append-only enforcement for evidence_files
CREATE TRIGGER IF NOT EXISTS trg_prevent_update_evidence_files
BEFORE UPDATE ON evidence_files
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_evidence_files
BEFORE DELETE ON evidence_files
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_ECONOMIC_EVIDENCE');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_delete_opportunity_windows
BEFORE DELETE ON opportunity_windows
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_DELETE_OPPORTUNITY_WINDOW');
END;

CREATE TRIGGER IF NOT EXISTS trg_prevent_update_closed_opportunity_windows
BEFORE UPDATE ON opportunity_windows
FOR EACH ROW
WHEN OLD.status = 'CLOSED'
BEGIN
    SELECT RAISE(ABORT, 'CANNOT_UPDATE_CLOSED_OPPORTUNITY_WINDOW');
END;

-- P1-4: Reject any status outside OK/UNKNOWN and validate conditional evidence
CREATE TRIGGER IF NOT EXISTS trg_validate_curve_points_insert
BEFORE INSERT ON curve_points
FOR EACH ROW
BEGIN
    SELECT CASE
        WHEN NEW.status NOT IN ('OK', 'UNKNOWN')
        THEN RAISE(ABORT, 'INVALID_CURVE_POINT_STATUS')

        WHEN NEW.target_time_ms IS NULL
            OR NEW.actual_state_time_ms IS NULL
            OR NEW.knowledge_ready_at_ms IS NULL
            OR NEW.selected_anchor_id IS NULL
            OR length(trim(NEW.selected_anchor_id)) = 0
            OR NEW.boot_id IS NULL
            OR length(trim(NEW.boot_id)) = 0
            OR NEW.source_resolution IS NULL
            OR length(trim(NEW.source_resolution)) = 0
        THEN RAISE(ABORT, 'MISSING_MANDATORY_POINT_TIMING_AND_EVIDENCE')

        WHEN NEW.status = 'OK' AND (
            NEW.profit_lower_raw IS NULL
            OR NEW.profit_upper_raw IS NULL
            OR NEW.reason IS NOT NULL
        ) THEN RAISE(ABORT, 'INVALID_OK_CURVE_POINT_EVIDENCE')

        WHEN NEW.status = 'OK' AND NEW.knowledge_ready_at_ms > NEW.target_time_ms
        THEN RAISE(ABORT, 'FUTURE_KNOWLEDGE_OK_POINT')

        WHEN NEW.status = 'UNKNOWN' AND (
            NEW.reason IS NULL
            OR length(trim(NEW.reason)) = 0
            OR NEW.profit_lower_raw IS NOT NULL
            OR NEW.profit_upper_raw IS NOT NULL
        ) THEN RAISE(ABORT, 'INVALID_UNKNOWN_CURVE_POINT_EVIDENCE')
    END;
END;
