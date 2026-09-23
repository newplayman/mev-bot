"""Guard: tools executed as scripts (tools/ on sys.path, repo root absent) must import cleanly.

The supervisor is launched as `python3 tools/capture_supervisor.py`; a `from tools.x import`
without a fallback silently disabled gap inspection (R13 audit, 2026-09-23).
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_capture_integrity_importable_as_script_module():
    code = "import sys; sys.path.insert(0, 'tools'); sys.path.remove('') if '' in sys.path else None; import capture_integrity"
    subprocess.run([sys.executable, "-c", code], cwd=ROOT / "tools" / "..", check=True)


def test_supervisor_sees_integrity_inspector():
    code = (
        "import sys; sys.path.insert(0, 'tools'); import capture_supervisor as s; "
        "assert s.inspect_capture_integrity is not None, 'gap inspection disabled'"
    )
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)
