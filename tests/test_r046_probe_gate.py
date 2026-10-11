import hashlib

from scripts.liq_wsnet.r046_gate_assess import assess


def manifest_for(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text('{"seq":1}\n')
    return {
        "elapsed_seconds": 3600,
        "probe_count": 50,
        "route_counts": {"official": 25, "blockrazor": 25},
        "random_seed": 918273,
        "source_path": str(source),
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "metric_bins": {"overall": {"n": 50, "denominator": 50}},
    }


def test_gate_assessment_flips_from_manifest_evidence(tmp_path):
    manifest = manifest_for(tmp_path)
    assert assess(manifest)["verdict"] == "PASS"
    manifest["elapsed_seconds"] = 3599
    result = assess(manifest)
    assert result["checks"]["recording_duration"] is False
    assert result["verdict"] == "BLOCKED"


def test_degenerate_metric_bin_is_reported_and_excluded(tmp_path):
    manifest = manifest_for(tmp_path)
    manifest["metric_bins"]["thin"] = {"n": 2, "denominator": 0}
    result = assess(manifest)
    assert result["metric_bins"]["thin"]["status"] == "DEGENERATE"
    assert result["metric_bins"]["thin"]["included_in_total"] is False
    assert result["verdict"] == "BLOCKED"
