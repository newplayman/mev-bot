"""Read-only entry into the immutable accepted runner; never arms or broadcasts."""
import argparse, hashlib, sys, time
from pathlib import Path
SRC = Path("/home/ubuntu/ohio_research/probe-timed-06151d32-20261011T1900Z/src")
SHA = "99f9b55042f9e6a3a1f4afb604cddc7bc5c275f6beecd1b9da4f5faed93b25ef"
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--preflight-output", type=Path, required=True)
    parser.add_argument("--preflight-only", action="store_true", required=True)
    args = parser.parse_args()
    if hashlib.sha256((SRC/"scripts/liq_wsnet/r028_trigger_runner.py").read_bytes()).hexdigest() != SHA:
        raise RuntimeError("accepted runner SHA changed")
    sys.path.insert(0, str(SRC))
    from scripts.liq_wsnet.r028_trigger_runner import preflight_cli
    return preflight_cli(args.config, args.preflight_output, time.time()+120)
if __name__ == "__main__":
    raise SystemExit(main())
