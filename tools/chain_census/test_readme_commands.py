"""Every `python3 -m tools.chain_census.<mod> ...` command in README.md must parse with the module's own argparse."""
import importlib
import re
import shlex
from pathlib import Path

import pytest

README = Path(__file__).with_name("README.md")


def readme_commands():
    text = README.read_text(encoding="utf-8")
    cmds = []
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        joined = re.sub(r"\\\n\s*", " ", block)
        for line in joined.splitlines():
            line = line.strip()
            if line.startswith("python3 -m tools.chain_census."):
                cmds.append(line)
    return cmds


def test_readme_has_all_pipeline_steps():
    mods = [shlex.split(c)[2].split(".")[-1] for c in readme_commands()]
    pipeline = ["health_watch", "collect", "gate", "collect", "token_decimals", "episodes", "attribution", "report",
                "collect", "attribution", "report", "onchain_quoter", "tri_scanner"]
    assert mods[-len(pipeline):] == pipeline
    assert {"topic_census", "profit_census", "collect"}.issubset(mods)


def test_readme_has_no_ionice():
    assert "ionice -c" not in README.read_text(encoding="utf-8").replace("ionice 无效", "")


@pytest.mark.parametrize("cmd", readme_commands())
def test_readme_command_parses(cmd):
    argv = shlex.split(cmd)
    mod = importlib.import_module(argv[2])
    ns = mod.parse_args(argv[3:])     # argparse exits (SystemExit) on any wrong/missing argument
    assert ns is not None
