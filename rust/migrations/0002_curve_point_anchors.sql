-- Migration 0002: Add per-curve-point anchor binding and immutable timing evidence
ALTER TABLE curve_points ADD COLUMN selected_anchor_id TEXT REFERENCES state_anchors(anchor_id);
ALTER TABLE curve_points ADD COLUMN target_time_ms INTEGER;
ALTER TABLE curve_points ADD COLUMN knowledge_ready_at_ms INTEGER;
ALTER TABLE curve_points ADD COLUMN boot_id TEXT;
ALTER TABLE curve_points ADD COLUMN source_resolution TEXT;
