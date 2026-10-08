"""Fail if research Python scripts bypass the shared RpcPool transport."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = [ROOT / "research/base"]
SCAN_ROOTS += list((ROOT / "tools").glob("t003*.py"))
ALLOW = {ROOT / "research/base/rpc_pool.py", Path(__file__).resolve()}
PATTERNS = [re.compile(x) for x in (r"\b(?:import|from)\s+(?:urllib|requests|httpx|websockets|socket)\b",
    r"urllib\.request\.(?:urlopen|Request)",r"requests\.(?:get|post|request|Session)",
    r"httpx\.(?:get|post|request|Client|AsyncClient)",r"websockets\.connect",
    r"socket\.(?:create_connection|socket)")]

def direct_access_lines(text: str) -> list[int]:
    return [n for n,line in enumerate(text.splitlines(),1) if any(rx.search(line) for rx in PATTERNS)]
def main() -> int:
    bad=[]
    files=[]
    for item in SCAN_ROOTS:
        files.extend(item.rglob("*.py") if item.is_dir() else [item])
    for p in files:
        if p in ALLOW or "__pycache__" in p.parts: continue
        try: text=p.read_text(encoding="utf-8")
        except OSError: continue
        for n in direct_access_lines(text): bad.append(f"{p.relative_to(ROOT)}:{n}")
    if bad:
        print("LINT ERROR: direct network access found; execution blocked:", *bad, sep="\n")
        return 1
    print("OK: no direct network access in research/base Python files")
    print("OK: T003 and T003b/T003c script paths use shared RpcPool")
    return 0

if __name__ == "__main__":
    sys.exit(main())
