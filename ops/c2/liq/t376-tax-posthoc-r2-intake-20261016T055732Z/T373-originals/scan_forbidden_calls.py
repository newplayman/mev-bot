#!/usr/bin/env python3
"""
Static AST Scanner for forbidden deletion and dangerous operations.
Scans files for rm, unlink, shutil.rmtree, os.remove, os.replace,
TemporaryDirectory, TempDir, delete file calls, wide ps/pgrep queries.
"""
import ast
import os
import sys
import json
from pathlib import Path

FORBIDDEN_CALLS = {
    "os.remove", "os.unlink", "os.replace", "shutil.rmtree",
    "remove", "unlink", "rmtree", "TemporaryDirectory", "TempDir"
}

FORBIDDEN_COMMAND_PATTERNS = [
    "rm ", "rmdir", "unlink ", "pgrep -f", "ps aux", "ps -ef", "killall"
]

def scan_file(filepath):
    results = {
        "file": str(filepath),
        "forbidden_calls": [],
        "forbidden_patterns": [],
        "passed": True
    }
    
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Pattern scan
    for line_no, line in enumerate(content.splitlines(), 1):
        for pat in FORBIDDEN_COMMAND_PATTERNS:
            if pat in line and not line.strip().startswith("#"):
                # Ignore if it is in comment or scan definition
                if "FORBIDDEN_COMMAND_PATTERNS" not in line and "pat in line" not in line:
                    results["forbidden_patterns"].append({
                        "line": line_no,
                        "pattern": pat,
                        "content": line.strip()
                    })

    # AST scan
    try:
        tree = ast.parse(content, filename=str(filepath))
        for node in ast.walk(tree):
            call_name = ""
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    call_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    val = ""
                    if isinstance(node.func.value, ast.Name):
                        val = node.func.value.id
                    call_name = f"{val}.{node.func.attr}" if val else node.func.attr
                
                if call_name in FORBIDDEN_CALLS:
                    # Ignore the scanner's own definition
                    if "FORBIDDEN_CALLS" not in getattr(node, "id", ""):
                        results["forbidden_calls"].append({
                            "line": getattr(node, "lineno", 0),
                            "call": call_name
                        })
    except Exception as e:
        results["ast_error"] = str(e)

    if results["forbidden_calls"] or results["forbidden_patterns"]:
        results["passed"] = False
        
    return results

def main():
    target_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    py_files = list(target_dir.glob("*.py"))
    
    report = []
    all_passed = True
    for p in sorted(py_files):
        if p.name == "scan_forbidden_calls.py":
            continue
        res = scan_file(p)
        if not res["passed"]:
            all_passed = False
        report.append(res)
        
    summary = {
        "target_dir": str(target_dir),
        "total_files_scanned": len(py_files),
        "all_passed": all_passed,
        "details": report
    }
    
    out_file = target_dir / "forbidden_scan.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
        
    print(f"Scan complete. All passed: {all_passed}. Details saved to {out_file}.")
    return 0 if all_passed else 1

if __name__ == "__main__":
    sys.exit(main())
