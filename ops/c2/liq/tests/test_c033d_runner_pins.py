import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
RUNNER = ROOT / "scripts/liq_wsnet/r028_trigger_runner.py"
EXPECTED = "e194f6471193a86eb388d866a898d14524bd357d99ab0400967fca8042d5b4ea"
EXPECTED_CONTROLLER = "ff044a63a68793b2732d2610f3cfe82c2199334574fa6b6737a64770cc9be20a"


def test_controller_generator_template_manifest_runner_pins_match_actual():
    import importlib.util

    controller_path = ROOT / "ops/c2/liq/c020_controller.py"
    spec = importlib.util.spec_from_file_location("c033d_controller", controller_path)
    controller = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = controller
    spec.loader.exec_module(controller)
    generator = (ROOT / "ops/c2/liq/feedguard/make_c020_batch1_config.py").read_text()
    generator_pin = re.search(r'^RUNNER_SHA256\s*=\s*"([0-9a-f]{64})"', generator, re.M).group(1)
    template = json.loads((ROOT / "ops/c2/liq/c020-config.template.json").read_text())
    manifest = json.loads((ROOT / "ops/c2/liq/c020-stage-manifest.json").read_text())
    actual = __import__("hashlib").sha256(RUNNER.read_bytes()).hexdigest()
    controller_sha = __import__("hashlib").sha256(controller_path.read_bytes()).hexdigest()

    assert actual == EXPECTED
    assert controller.ACCEPTED_RUNNER_SHA256 == generator_pin == template["runner_sha256"] == manifest["runner_sha256_required"] == actual
    assert controller_sha == EXPECTED_CONTROLLER
    assert manifest["candidate_sha256"]["ops/c2/liq/c020_controller.py"] == controller_sha
    assert manifest["c034_route_binding"]["controller_sha256"] == controller_sha
    test_path = ROOT / "ops/c2/liq/tests/test_c033d_runner_pins.py"
    test_sha = __import__("hashlib").sha256(test_path.read_bytes()).hexdigest()
    assert manifest["candidate_sha256"]["ops/c2/liq/tests/test_c033d_runner_pins.py"] == test_sha
    assert "/c020-c033d-candidate/src/scripts/liq_wsnet/r028_trigger_runner.py" in template["runner_path"]
    assert "probe-timed-06151d32" not in template["runner_path"]
    assert controller.verify_accepted_runner(RUNNER) == actual
