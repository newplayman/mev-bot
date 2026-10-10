"""
G025 End-to-End Pipeline
固化自原外置流水线代码，执行数据验真、去重、经济学重算与摘要生成。
"""

import os
import sys
import json
import hashlib

# Add current directory to path
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from gen_g025_parser import (
    validate_rpc_response,
    deduplicate_logs,
    calculate_tx_receipt_gas,
    calculate_liquity_redemption_economics,
    extract_signers_stats
)
from gen_g025_summary import generate_summary

BASE_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g025"
REPAIR_DIR = os.path.join(BASE_DIR, "repair-high-result")


def verify_manifest_integrity(manifest_path):
    """验证 manifest 中记录的所有 raw 文件的 SHA256 哈希值"""
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    print(f"Verifying {len(manifest)} files in manifest {manifest_path}...")
    verified = 0
    for item in manifest:
        filepath = item["raw_path"]
        expected_sha = item["sha256"]
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Raw file missing: {filepath}")
        with open(filepath, "rb") as f:
            actual_sha = hashlib.sha256(f.read()).hexdigest()
        if actual_sha != expected_sha:
            raise ValueError(f"SHA mismatch for {item['name']}: expected {expected_sha}, got {actual_sha}")
        verified += 1
    print(f"All {verified} files verified successfully against SHA256 hashes.")
    return True


def run_pipeline():
    print("=== Running G025 End-to-End Pipeline ===")
    full_manifest_path = os.path.join(REPAIR_DIR, "manifest.json")
    if os.path.exists(full_manifest_path):
        verify_manifest_integrity(full_manifest_path)
    
    # Run Summary Generation
    matrix, two_samples = generate_summary()
    print("=== Pipeline Finished Successfully ===")


if __name__ == "__main__":
    run_pipeline()
