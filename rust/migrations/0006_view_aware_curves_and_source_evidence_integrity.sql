-- Migration 0006: View-Aware Curves, Evidence Versioning, and Source Evidence Integrity
-- Strictly forward-only and data-preserving. Preserves all canonical v5 rows without business table drops.
-- Pre-v6 legacy rows retain NULL in newly added columns and remain explicitly legacy-unverified.

-- 1. Additive columns to curve_points for view-aware timing, source provenance, gap code, and boundary proof revalidation
ALTER TABLE curve_points ADD COLUMN received_at_ms INTEGER;
ALTER TABLE curve_points ADD COLUMN reconstructed_at_ms INTEGER;
ALTER TABLE curve_points ADD COLUMN timing_uncertainty_ms INTEGER;
ALTER TABLE curve_points ADD COLUMN source_provenance TEXT;
ALTER TABLE curve_points ADD COLUMN gap_code TEXT;
ALTER TABLE curve_points ADD COLUMN boundary_block_number INTEGER;
ALTER TABLE curve_points ADD COLUMN boundary_block_hash TEXT;
ALTER TABLE curve_points ADD COLUMN boundary_complete_prefix INTEGER CHECK(boundary_complete_prefix IS NULL OR boundary_complete_prefix IN (0, 1));
ALTER TABLE curve_points ADD COLUMN boundary_covered_through_ms INTEGER;
ALTER TABLE curve_points ADD COLUMN boundary_source_agreement TEXT;
ALTER TABLE curve_points ADD COLUMN evidence_version TEXT;

-- 2. Additive columns to opportunity_quote_samples for strict v6 quote evidence integrity
ALTER TABLE opportunity_quote_samples ADD COLUMN received_at_ms INTEGER;
ALTER TABLE opportunity_quote_samples ADD COLUMN knowledge_ready_at_ms INTEGER;
ALTER TABLE opportunity_quote_samples ADD COLUMN source_provenance TEXT;
ALTER TABLE opportunity_quote_samples ADD COLUMN source_resolution TEXT;
ALTER TABLE opportunity_quote_samples ADD COLUMN timing_uncertainty_ms INTEGER;
ALTER TABLE opportunity_quote_samples ADD COLUMN evidence_version TEXT;

-- 3. Additive columns to capital_events for explicit candidate provenance and ready-time gate
ALTER TABLE capital_events ADD COLUMN knowledge_ready_at_ms INTEGER;
ALTER TABLE capital_events ADD COLUMN quote_sample_id TEXT REFERENCES opportunity_quote_samples(sample_id);
ALTER TABLE capital_events ADD COLUMN evidence_version TEXT;

-- 4. Additive columns to opportunity_observation_ledger for explicit anchor binding
ALTER TABLE opportunity_observation_ledger ADD COLUMN anchor_id TEXT;
ALTER TABLE opportunity_observation_ledger ADD COLUMN block_hash TEXT;
ALTER TABLE opportunity_observation_ledger ADD COLUMN complete_prefix INTEGER CHECK(complete_prefix IS NULL OR complete_prefix IN (0, 1));
ALTER TABLE opportunity_observation_ledger ADD COLUMN source_provenance TEXT;
ALTER TABLE opportunity_observation_ledger ADD COLUMN evidence_version TEXT;

-- 4b. Strict v6 validation trigger for opportunity_observation_ledger
DROP TRIGGER IF EXISTS trg_validate_opportunity_observation_ledger_insert;

CREATE TRIGGER IF NOT EXISTS trg_validate_opportunity_observation_ledger_insert
BEFORE INSERT ON opportunity_observation_ledger
FOR EACH ROW
BEGIN
    SELECT CASE
        -- Strict v6 requirement
        WHEN NEW.evidence_version != 'v6' OR NEW.evidence_version IS NULL
        THEN RAISE(ABORT, 'INVALID_EVIDENCE_VERSION')

        -- POSITIVE and COMPLETE_NONPOSITIVE require full 4-field source evidence
        WHEN NEW.classification IN ('POSITIVE', 'COMPLETE_NONPOSITIVE') AND (
            NEW.anchor_id IS NULL OR length(trim(NEW.anchor_id)) = 0
        ) THEN RAISE(ABORT, 'UNVERIFIED_STATE_ANCHOR')

        WHEN NEW.classification IN ('POSITIVE', 'COMPLETE_NONPOSITIVE') AND (
            NEW.block_hash IS NULL OR length(trim(NEW.block_hash)) = 0
        ) THEN RAISE(ABORT, 'BOUNDARY_HASH_MISMATCH')

        WHEN NEW.classification IN ('POSITIVE', 'COMPLETE_NONPOSITIVE') AND (
            NEW.complete_prefix IS NULL OR NEW.complete_prefix != 1
        ) THEN RAISE(ABORT, 'INCOMPLETE_PREFIX')

        WHEN NEW.classification IN ('POSITIVE', 'COMPLETE_NONPOSITIVE') AND (
            NEW.source_provenance IS NULL OR length(trim(NEW.source_provenance)) = 0
        ) THEN RAISE(ABORT, 'SOURCE_AGREEMENT_MISMATCH')

        -- If anchor_id is provided (mandatory for POSITIVE/COMPLETE_NONPOSITIVE, optional for INCOMPLETE)
        WHEN NEW.anchor_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
        ) THEN RAISE(ABORT, 'UNVERIFIED_STATE_ANCHOR')

        WHEN NEW.anchor_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
              AND a.block_number = NEW.block_number
        ) THEN RAISE(ABORT, 'CROSS_BLOCK_ANCHOR')

        WHEN NEW.anchor_id IS NOT NULL AND NEW.block_hash IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
              AND lower(a.block_hash) = lower(NEW.block_hash)
        ) THEN RAISE(ABORT, 'BOUNDARY_HASH_MISMATCH')

        WHEN NEW.anchor_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
              AND a.complete_prefix = 1
        ) THEN RAISE(ABORT, 'INCOMPLETE_PREFIX')

        WHEN NEW.anchor_id IS NOT NULL AND NEW.complete_prefix IS NOT NULL AND NEW.complete_prefix != 1
        THEN RAISE(ABORT, 'INCOMPLETE_PREFIX')

        WHEN NEW.anchor_id IS NOT NULL AND NEW.source_provenance IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
              AND lower(a.source_agreement) = lower(NEW.source_provenance)
        ) THEN RAISE(ABORT, 'SOURCE_AGREEMENT_MISMATCH')
    END;
END;

-- 5. Replace curve points trigger with strict v6-enforcing, view-aware, evidence-validating trigger
DROP TRIGGER IF EXISTS trg_validate_curve_points_insert;

CREATE TRIGGER IF NOT EXISTS trg_validate_curve_points_insert
BEFORE INSERT ON curve_points
FOR EACH ROW
BEGIN
    SELECT CASE
        -- Strict v6 requirement on all new writes (both OK and UNKNOWN). Pre-v6 legacy rows had NULL.
        WHEN NEW.evidence_version != 'v6' OR NEW.evidence_version IS NULL
        THEN RAISE(ABORT, 'INVALID_EVIDENCE_VERSION')

        -- Validate point status domain
        WHEN NEW.status NOT IN ('OK', 'UNKNOWN')
        THEN RAISE(ABORT, 'INVALID_CURVE_POINT_STATUS')

        -- UNKNOWN requirements:
        -- - profit MUST be NULL
        -- - target_time_ms MUST be present
        -- - reason MUST be non-empty
        -- - source_provenance MUST be non-empty
        -- - gap_code MUST be non-empty and in controlled set
        WHEN NEW.status = 'UNKNOWN' AND (
            NEW.profit_lower_raw IS NOT NULL
            OR NEW.profit_upper_raw IS NOT NULL
            OR NEW.target_time_ms IS NULL
            OR NEW.reason IS NULL
            OR length(trim(NEW.reason)) = 0
            OR NEW.source_provenance IS NULL
            OR length(trim(NEW.source_provenance)) = 0
            OR NEW.gap_code IS NULL
            OR length(trim(NEW.gap_code)) = 0
        ) THEN RAISE(ABORT, 'INVALID_UNKNOWN_CURVE_POINT_EVIDENCE')

        WHEN NEW.status = 'UNKNOWN' AND NEW.gap_code NOT IN (
            'SOURCE_UNAVAILABLE',
            'INSUFFICIENT_HISTORY',
            'FUTURE_KNOWLEDGE',
            'BOUNDARY_UNPROVEN',
            'BOUNDARY_COVERAGE_INSUFFICIENT',
            'HORIZON_OVERFLOW',
            'NO_CANDIDATE_OBSERVATION',
            'CLOCK_COHERENCE_MISMATCH',
            'SOURCE_AGREEMENT_MISMATCH',
            'UNVERIFIED_STATE_ANCHOR',
            'INCOMPLETE_PREFIX',
            'BOOT_COHERENCE_MISMATCH',
            'STATE_GAP',
            'STATE_NOT_READY',
            'INVALID_ANCHOR',
            'EMPTY_BOOT_ID',
            'BOUNDARY_BLOCK_MISMATCH',
            'BOUNDARY_HASH_MISMATCH',
            'INSUFFICIENT_TIME_RESOLUTION',
            'MISSING_SOURCE_RESOLUTION',
            'LEGACY_UNVERIFIED'
        ) THEN RAISE(ABORT, 'INVALID_UNKNOWN_GAP_CODE')

        -- OK requirements: all evidence, timing, resolution, provenance fields mandatory
        WHEN NEW.status = 'OK' AND (
            NEW.target_time_ms IS NULL
            OR NEW.actual_state_time_ms IS NULL
            OR NEW.received_at_ms IS NULL
            OR NEW.knowledge_ready_at_ms IS NULL
            OR NEW.selected_anchor_id IS NULL
            OR length(trim(NEW.selected_anchor_id)) = 0
            OR NEW.boot_id IS NULL
            OR length(trim(NEW.boot_id)) = 0
            OR NEW.source_provenance IS NULL
            OR length(trim(NEW.source_provenance)) = 0
            OR NEW.source_resolution IS NULL
            OR length(trim(NEW.source_resolution)) = 0
        ) THEN RAISE(ABORT, 'MISSING_MANDATORY_POINT_TIMING_AND_EVIDENCE')

        -- OK requirements: profit bounds mandatory, reason and gap_code must be NULL
        WHEN NEW.status = 'OK' AND (
            NEW.profit_lower_raw IS NULL
            OR NEW.profit_upper_raw IS NULL
            OR NEW.reason IS NOT NULL
            OR NEW.gap_code IS NOT NULL
        ) THEN RAISE(ABORT, 'INVALID_OK_CURVE_POINT_EVIDENCE')

        -- OK points must reference a verified anchor with complete_prefix = 1
        WHEN NEW.status = 'OK' AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.selected_anchor_id
              AND a.complete_prefix = 1
        ) THEN RAISE(ABORT, 'UNVERIFIED_STATE_ANCHOR')

        -- Common OK timing invariant: actual state time must be at or before target
        WHEN NEW.status = 'OK' AND NEW.actual_state_time_ms > NEW.target_time_ms
        THEN RAISE(ABORT, 'FUTURE_STATE_OK_POINT')

        -- Clock coherence: actual_state_time <= received_at <= knowledge_ready
        WHEN NEW.status = 'OK' AND (
            NEW.actual_state_time_ms > NEW.received_at_ms
            OR NEW.received_at_ms > NEW.knowledge_ready_at_ms
        ) THEN RAISE(ABORT, 'CLOCK_COHERENCE_MISMATCH')

        -- Clock coherence: reconstructed_at >= knowledge_ready
        WHEN NEW.status = 'OK' AND NEW.reconstructed_at_ms IS NOT NULL AND (
            NEW.reconstructed_at_ms < NEW.knowledge_ready_at_ms
        ) THEN RAISE(ABORT, 'CLOCK_COHERENCE_MISMATCH')

        -- Causal (C) OK point requirements:
        -- Knowledge must be ready at or before target (FUTURE_KNOWLEDGE_OK_POINT)
        WHEN NEW.view = 'C' AND NEW.status = 'OK' AND NEW.knowledge_ready_at_ms > NEW.target_time_ms
        THEN RAISE(ABORT, 'FUTURE_KNOWLEDGE_OK_POINT')

        -- Causal (C) OK point: reconstructed_at must also be at or before target
        WHEN NEW.view = 'C' AND NEW.status = 'OK' AND NEW.reconstructed_at_ms IS NOT NULL AND NEW.reconstructed_at_ms > NEW.target_time_ms
        THEN RAISE(ABORT, 'FUTURE_KNOWLEDGE_OK_POINT')

        -- Selected state anchor must exist and match source_provenance
        WHEN NEW.status = 'OK' AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.selected_anchor_id
              AND a.complete_prefix = 1
              AND lower(a.source_agreement) = lower(NEW.source_provenance)
        ) THEN RAISE(ABORT, 'UNVERIFIED_STATE_ANCHOR')

        -- Anchor timing: point received and ready must be at or after anchor received and ready
        WHEN NEW.status = 'OK' AND EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.selected_anchor_id
              AND (NEW.received_at_ms < a.received_at_ms OR NEW.knowledge_ready_at_ms < a.knowledge_ready_at_ms)
        ) THEN RAISE(ABORT, 'ANCHOR_TIMING_MISMATCH')

        -- Both Retrospective (R) and Causal (C) OK points require boundary proof
        WHEN NEW.status = 'OK' AND (
            NEW.boundary_block_number IS NULL
            OR NEW.boundary_block_hash IS NULL
            OR NEW.boundary_complete_prefix IS NULL
            OR NEW.boundary_covered_through_ms IS NULL
            OR NEW.boundary_source_agreement IS NULL
        ) THEN RAISE(ABORT, 'BOUNDARY_UNPROVEN')

        -- If boundary proof is provided, complete_prefix must be 1
        WHEN NEW.status = 'OK' AND NEW.boundary_complete_prefix IS NOT NULL AND NEW.boundary_complete_prefix != 1
        THEN RAISE(ABORT, 'INCOMPLETE_PREFIX')

        -- If boundary proof is provided, coverage must cover actual state time and target time
        WHEN NEW.status = 'OK' AND NEW.boundary_covered_through_ms IS NOT NULL AND (
            NEW.boundary_covered_through_ms < NEW.actual_state_time_ms
            OR NEW.boundary_covered_through_ms < NEW.target_time_ms
        ) THEN RAISE(ABORT, 'BOUNDARY_COVERAGE_INSUFFICIENT')

        -- If boundary proof is provided, block number must match selected state anchor block number
        WHEN NEW.status = 'OK' AND NEW.boundary_block_number IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.selected_anchor_id
              AND a.block_number = NEW.boundary_block_number
        ) THEN RAISE(ABORT, 'BOUNDARY_BLOCK_MISMATCH')

        -- If boundary proof is provided, block hash must match selected state anchor block hash (case-insensitive)
        WHEN NEW.status = 'OK' AND NEW.boundary_block_hash IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.selected_anchor_id
              AND lower(a.block_hash) = lower(NEW.boundary_block_hash)
        ) THEN RAISE(ABORT, 'BOUNDARY_HASH_MISMATCH')

        -- Boundary proof source agreement binds to source_provenance and state_anchors.source_agreement, NOT source_resolution
        WHEN NEW.status = 'OK' AND NEW.boundary_source_agreement IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.selected_anchor_id
              AND lower(a.source_agreement) = lower(NEW.boundary_source_agreement)
        ) THEN RAISE(ABORT, 'SOURCE_AGREEMENT_MISMATCH')

        WHEN NEW.status = 'OK' AND NEW.boundary_source_agreement IS NOT NULL AND lower(NEW.boundary_source_agreement) != lower(NEW.source_provenance)
        THEN RAISE(ABORT, 'SOURCE_AGREEMENT_MISMATCH')
    END;
END;

-- 6. Replace quote sample anchor trigger with strict v6 validation
DROP TRIGGER IF EXISTS trg_validate_quote_sample_anchor;

CREATE TRIGGER IF NOT EXISTS trg_validate_quote_sample_insert
BEFORE INSERT ON opportunity_quote_samples
FOR EACH ROW
BEGIN
    SELECT CASE
        -- Require exact v6 evidence version
        WHEN NEW.evidence_version != 'v6' OR NEW.evidence_version IS NULL
        THEN RAISE(ABORT, 'INVALID_EVIDENCE_VERSION')

        -- Anchor identity mandatory
        WHEN NEW.anchor_id IS NULL OR length(trim(NEW.anchor_id)) = 0
            OR NEW.anchor_hash IS NULL OR length(trim(NEW.anchor_hash)) = 0
        THEN RAISE(ABORT, 'UNVERIFIED_STATE_ANCHOR')

        -- Require mandatory quote timing and provenance fields
        WHEN NEW.received_at_ms IS NULL
            OR NEW.knowledge_ready_at_ms IS NULL
            OR NEW.source_provenance IS NULL OR length(trim(NEW.source_provenance)) = 0
            OR NEW.source_resolution IS NULL OR length(trim(NEW.source_resolution)) = 0
        THEN RAISE(ABORT, 'MISSING_MANDATORY_QUOTE_EVIDENCE')

        -- Clock coherence: state_time <= received_at <= ready
        WHEN NEW.state_time_ms IS NOT NULL AND NEW.state_time_ms > NEW.received_at_ms
        THEN RAISE(ABORT, 'CLOCK_COHERENCE_MISMATCH')

        WHEN NEW.received_at_ms > NEW.knowledge_ready_at_ms
        THEN RAISE(ABORT, 'CLOCK_COHERENCE_MISMATCH')

        -- Match state_anchor: anchor_id, full block_hash, block_number, complete_prefix = 1
        WHEN NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
              AND lower(a.block_hash) = lower(NEW.anchor_hash)
              AND a.block_number = NEW.block_number
              AND a.complete_prefix = 1
        ) THEN RAISE(ABORT, 'UNVERIFIED_STATE_ANCHOR')

        -- Quote timing not earlier than matching state_anchor observed times
        WHEN NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
              AND NEW.received_at_ms >= a.received_at_ms
              AND NEW.knowledge_ready_at_ms >= a.knowledge_ready_at_ms
        ) THEN RAISE(ABORT, 'QUOTE_EARLIER_THAN_ANCHOR')

        -- Source provenance must match anchor source agreement
        WHEN NOT EXISTS (
            SELECT 1 FROM state_anchors a
            WHERE a.anchor_id = NEW.anchor_id
              AND lower(a.source_agreement) = lower(NEW.source_provenance)
        ) THEN RAISE(ABORT, 'SOURCE_AGREEMENT_MISMATCH')
    END;
END;

-- 7. Capital event timing and quote provenance trigger
DROP TRIGGER IF EXISTS trg_validate_capital_event_selected_at;

CREATE TRIGGER IF NOT EXISTS trg_validate_capital_event_selected_at
BEFORE INSERT ON capital_events
FOR EACH ROW
BEGIN
    SELECT CASE
        -- Require exact v6 evidence version
        WHEN NEW.evidence_version != 'v6' OR NEW.evidence_version IS NULL
        THEN RAISE(ABORT, 'INVALID_EVIDENCE_VERSION')

        -- Require quote_sample_id and knowledge_ready_at_ms
        WHEN NEW.quote_sample_id IS NULL OR length(trim(NEW.quote_sample_id)) = 0
            OR NEW.knowledge_ready_at_ms IS NULL
        THEN RAISE(ABORT, 'CAPITAL_EVENT_QUOTE_REQUIRED')

        -- Referenced quote must exist, be v6, and have knowledge_ready_at_ms
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.evidence_version = 'v6'
              AND qs.knowledge_ready_at_ms IS NOT NULL
        ) THEN RAISE(ABORT, 'LEGACY_QUOTE_SAMPLE_REJECTED')

        -- Event ready EXACTLY equals referenced quote's knowledge_ready_at_ms
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.knowledge_ready_at_ms = NEW.knowledge_ready_at_ms
        ) THEN RAISE(ABORT, 'CAPITAL_EVENT_READY_MISMATCH')

        -- Event run equals quote run
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.run_id = NEW.run_id
        ) THEN RAISE(ABORT, 'CAPITAL_EVENT_RUN_MISMATCH')

        -- Event amount equals quote input amount
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.input_amount_raw = NEW.amount_in_raw
        ) THEN RAISE(ABORT, 'CAPITAL_EVENT_AMOUNT_MISMATCH')

        -- Selected at cannot precede knowledge ready
        WHEN NEW.selected_at_ms < NEW.knowledge_ready_at_ms
        THEN RAISE(ABORT, 'CAPITAL_SELECTED_BEFORE_KNOWLEDGE_READY')
    END;
END;

-- 8. Fail-closed verified v6 SQL view for downstream consumers
CREATE VIEW IF NOT EXISTS v6_verified_curve_points AS
SELECT * FROM curve_points
WHERE evidence_version = 'v6' AND status = 'OK';

-- 9. Immutable Capital Decision Ledger for Causal Online Full Grid Scheduling
CREATE TABLE IF NOT EXISTS capital_decision_ledger (
    decision_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    scenario_id TEXT NOT NULL,
    quote_sample_id TEXT NOT NULL REFERENCES opportunity_quote_samples(sample_id),
    block_number INTEGER NOT NULL,
    amount_in_raw TEXT NOT NULL,
    net_profit_raw TEXT,
    knowledge_ready_at_ms INTEGER NOT NULL,
    decision_at_ms INTEGER NOT NULL,
    decision TEXT NOT NULL CHECK(decision IN ('SELECTED', 'REJECTED')),
    reason TEXT NOT NULL,
    event_id TEXT,
    evidence_version TEXT NOT NULL CHECK(evidence_version = 'v6'),
    created_at_ms INTEGER NOT NULL,
    UNIQUE(scenario_id, quote_sample_id)
);

CREATE INDEX IF NOT EXISTS idx_decision_ledger_scenario ON capital_decision_ledger(scenario_id, decision_at_ms);
CREATE INDEX IF NOT EXISTS idx_decision_ledger_quote ON capital_decision_ledger(quote_sample_id);

CREATE TRIGGER IF NOT EXISTS trg_capital_decision_ledger_no_update
BEFORE UPDATE ON capital_decision_ledger
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'CAPITAL_DECISION_LEDGER_IMMUTABLE');
END;

CREATE TRIGGER IF NOT EXISTS trg_capital_decision_ledger_no_delete
BEFORE DELETE ON capital_decision_ledger
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'CAPITAL_DECISION_LEDGER_IMMUTABLE');
END;

CREATE TRIGGER IF NOT EXISTS trg_capital_decision_ledger_insert
BEFORE INSERT ON capital_decision_ledger
FOR EACH ROW
BEGIN
    SELECT CASE
        -- Strict v6 requirement
        WHEN NEW.evidence_version != 'v6' OR NEW.evidence_version IS NULL
        THEN RAISE(ABORT, 'INVALID_EVIDENCE_VERSION')

        -- Referenced quote must exist and be v6
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.evidence_version = 'v6'
        ) THEN RAISE(ABORT, 'INVALID_QUOTE_EVIDENCE')

        -- Must match quote run_id
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.run_id = NEW.run_id
        ) THEN RAISE(ABORT, 'DECISION_RUN_MISMATCH')

        -- Must match quote block_number
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.block_number = NEW.block_number
        ) THEN RAISE(ABORT, 'DECISION_BLOCK_MISMATCH')

        -- Must match quote input_amount_raw
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.input_amount_raw = NEW.amount_in_raw
        ) THEN RAISE(ABORT, 'DECISION_AMOUNT_MISMATCH')

        -- Must match quote net_profit_raw (including NULL symmetry)
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND (
                  (NEW.net_profit_raw IS NULL AND qs.net_profit_raw IS NULL)
                  OR (NEW.net_profit_raw IS NOT NULL AND qs.net_profit_raw IS NOT NULL AND NEW.net_profit_raw = qs.net_profit_raw)
              )
        ) THEN RAISE(ABORT, 'DECISION_PROFIT_MISMATCH')

        -- Must match quote knowledge_ready_at_ms
        WHEN NOT EXISTS (
            SELECT 1 FROM opportunity_quote_samples qs
            WHERE qs.sample_id = NEW.quote_sample_id
              AND qs.knowledge_ready_at_ms = NEW.knowledge_ready_at_ms
        ) THEN RAISE(ABORT, 'DECISION_READY_MISMATCH')

        -- Decision at cannot precede knowledge ready, except for explicit KNOWLEDGE_NOT_READY rejection
        WHEN NEW.decision = 'SELECTED' AND NEW.decision_at_ms < NEW.knowledge_ready_at_ms
        THEN RAISE(ABORT, 'DECISION_BEFORE_KNOWLEDGE_READY')

        WHEN NEW.decision_at_ms < NEW.knowledge_ready_at_ms AND NEW.reason != 'KNOWLEDGE_NOT_READY'
        THEN RAISE(ABORT, 'DECISION_BEFORE_KNOWLEDGE_READY')

        -- Valid decision enum
        WHEN NEW.decision NOT IN ('SELECTED', 'REJECTED')
        THEN RAISE(ABORT, 'INVALID_DECISION')

        -- Controlled reason set
        WHEN NEW.reason NOT IN (
            'ACCEPTED',
            'SELECTED',
            'COST_UNKNOWN',
            'PROFIT_UNKNOWN',
            'NON_POSITIVE_NET_PROFIT',
            'KNOWLEDGE_NOT_READY',
            'CAPITAL_CAPACITY',
            'POOL_CONFLICT',
            'DUPLICATE_QUOTE',
            'CLOCK_OVERFLOW'
        ) THEN RAISE(ABORT, 'INVALID_DECISION_REASON')

        -- When SELECTED: event_id must not be null and must exist in capital_events with matching scenario, quote, and run
        WHEN NEW.decision = 'SELECTED' AND (
            NEW.event_id IS NULL OR NOT EXISTS (
                SELECT 1 FROM capital_events ce
                WHERE ce.event_id = NEW.event_id
                  AND ce.scenario_id = NEW.scenario_id
                  AND ce.quote_sample_id = NEW.quote_sample_id
                  AND ce.run_id = NEW.run_id
            )
        ) THEN RAISE(ABORT, 'SELECTED_DECISION_MISSING_OR_MISMATCHED_EVENT')

        -- When REJECTED: event_id must be null
        WHEN NEW.decision = 'REJECTED' AND NEW.event_id IS NOT NULL
        THEN RAISE(ABORT, 'REJECTED_DECISION_MUST_NOT_HAVE_EVENT')
    END;
END;

-- 10. Update capital_scenarios prevent update trigger to allow finalization from INCOMPLETE to VALID/CENSORED
DROP TRIGGER IF EXISTS trg_prevent_update_capital_scenarios;

CREATE TRIGGER IF NOT EXISTS trg_prevent_update_capital_scenarios
BEFORE UPDATE ON capital_scenarios
BEGIN
    SELECT CASE
        WHEN OLD.status IN ('VALID', 'CENSORED')
        THEN RAISE(ABORT, 'CANNOT_UPDATE_ECONOMIC_EVIDENCE')
    END;
END;
