#!/usr/bin/env python3
"""Build a fresh, source-only T009 terminal summary candidate; never stages a node run."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

REPO = Path(__file__).resolve().parents[2]
B = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
DELIVERY = B / "ops/t2/census/T009_shadowfill/terminalev_luna7"
RUNTIME_STATE = B / "ops/t2/census/T009_shadowfill/stagebackpressure_luna1/runtime_state.json"
UPSTREAM_ACCEPTANCE = B / "ops/t2/census/T009_shadowfill/ownerbudget_luna1/SOURCE_ACCEPTANCE.json"
HELPER = "tools/chain_census/t009_terminal_ev_summary.py"


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, obj: dict) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def main() -> None:
    if not DELIVERY.is_dir():
        raise SystemExit(f"DELIVERY_ROOT_MUST_BE_PRECREATED_AFTER_TESTS:{DELIVERY}")
    pkg = DELIVERY / "package"
    if pkg.exists():
        raise SystemExit(f"REFUSE_EXISTING_PACKAGE:{pkg}")
    runtime = json.loads(RUNTIME_STATE.read_text(encoding="utf-8"))
    upstream_acceptance_sha = sha(UPSTREAM_ACCEPTANCE)
    if upstream_acceptance_sha != runtime["package"]["source_acceptance_sha256"]:
        raise SystemExit("UPSTREAM_ACCEPTANCE_DOES_NOT_MATCH_STAGE_WITNESS")
    upstream_acceptance = json.loads(UPSTREAM_ACCEPTANCE.read_text(encoding="utf-8"))
    if (upstream_acceptance.get("accepted") is not True
            or upstream_acceptance.get("accepted_source_only") is not True
            or upstream_acceptance.get("source_manifest_sha256") != runtime["package"]["source_manifest_sha256"]
            or upstream_acceptance.get("collector_sha256") != runtime["package"]["collector_sha256"]
            or upstream_acceptance.get("owner_sha256") != runtime["package"]["owner_sha256"]
            or upstream_acceptance.get("source_commit") != runtime["package"]["source_commit"]):
        raise SystemExit("UPSTREAM_ACCEPTANCE_CONTENT_DOES_NOT_MATCH_STAGE_WITNESS")
    source_manifest_sha = runtime["package"]["source_manifest_sha256"]
    source_root = runtime["source_root"]
    run_root = runtime["run_root"]
    run_dir = f"{run_root}/run"
    helper_root = f"{run_root}/src_terminalev_luna7/package"
    identities = [{"pid": p["pid"], "start_ticks": p["start_ticks"], "boot_id": runtime["linux_boot_id"]}
                  for p in runtime["processes"]]
    helper_sha = sha(REPO / HELPER)
    terminal_acceptance = f"{run_dir}/TERMINAL_EV_SOURCE_ACCEPTANCE_{helper_sha[:12]}.json"
    upstream_reference = f"{run_dir}/TERMINAL_EV_UPSTREAM_SOURCE_ACCEPTANCE_{helper_sha[:12]}.json"
    pkg.mkdir(parents=True)
    dst_helper = pkg / HELPER
    dst_helper.parent.mkdir(parents=True)
    shutil.copyfile(REPO / HELPER, dst_helper)
    upstream_reference_file = pkg / "UPSTREAM_SOURCE_ACCEPTANCE_REFERENCE.json"
    shutil.copyfile(UPSTREAM_ACCEPTANCE, upstream_reference_file)
    if sha(upstream_reference_file) != upstream_acceptance_sha:
        raise SystemExit("UPSTREAM_REFERENCE_COPY_SHA_MISMATCH")
    contract = {
        "task": "T009_TERMINAL_EV_SUMMARY", "scope": "POST_STOP_READONLY_STREAMING_SUMMARY",
        "accepted": False, "runtime_started": False, "node_actions_count": 0,
        "node_execution_permitted": False, "python_dependencies": "Python standard library only",
        "required_parent_acceptance": {
            "path": terminal_acceptance, "accepted": True,
            "accepted_source_only": True, "run_id": runtime["run_id"], "run_dir": run_dir,
            "source_root": source_root, "source_manifest_sha256": source_manifest_sha,
            "upstream_source_acceptance": {"referenced_path": upstream_reference,
                "sha256": upstream_acceptance_sha,
                "source_package_file": "UPSTREAM_SOURCE_ACCEPTANCE_REFERENCE.json",
                "reference_file_semantics": "provenance bytes only; it does not grant or imply permission to stage or execute this terminal summary",
                "stage_instruction": "Parent may stage these exact bytes only at referenced_path; preserve existing run/SOURCE_ACCEPTANCE.json."},
            "collector_sha256": runtime["package"]["collector_sha256"],
            "owner_sha256": runtime["package"]["owner_sha256"], "terminal_helper_sha256": helper_sha,
            "captured_processes": identities,
            "parent_acceptance_sha256_cli_argument": "required exact SHA256 of this entire new marker file",
        },
        "preconditions": ["P4_WINDOW absent", "root usage <= 85%", "owner_state status STOPPED",
                          "all captured PID/start_ticks/boot_id identities exited", "all inputs and full source package stable by inode/size/mtime/SHA256"],
        "command": (f"nice -n 19 /usr/bin/python3 {helper_root}/{HELPER} "
                    f"--run-dir {run_dir} --parent-acceptance {terminal_acceptance} "
                    "--parent-acceptance-sha256 <parent-computed-whole-file-sha256> "
                    f"--out-file {run_dir}/terminal_ev_summary.json"),
    }
    write_json(pkg / "RUNTIME_CONTRACT.json", contract)
    files = {HELPER: sha(dst_helper), "RUNTIME_CONTRACT.json": sha(pkg / "RUNTIME_CONTRACT.json"),
             "UPSTREAM_SOURCE_ACCEPTANCE_REFERENCE.json": sha(upstream_reference_file)}
    package_manifest = {"package_type": "stdlib_terminal_summary_cli_closure", "files": files,
                        "source_run_manifest_sha256_required_at_runtime": source_manifest_sha,
                        "upstream_source_acceptance_sha256": upstream_acceptance_sha,
                        "upstream_source_acceptance_reference_path": upstream_reference,
                        "terminal_parent_acceptance_path": terminal_acceptance,
                        "collector_sha256": runtime["package"]["collector_sha256"],
                        "owner_sha256": runtime["package"]["owner_sha256"],
                        "terminal_helper_sha256": helper_sha}
    write_json(pkg / "delivery_manifest.json", package_manifest)
    manifest_sha = sha(pkg / "delivery_manifest.json")
    bundle = DELIVERY / "t009_terminalev_luna7_bundle.tar.gz"
    if bundle.exists(): raise SystemExit(f"REFUSE_EXISTING_BUNDLE:{bundle}")
    with tarfile.open(bundle, "w:gz") as tar:
        for f in sorted(pkg.rglob("*")):
            if f.is_file(): tar.add(f, arcname=f"package/{f.relative_to(pkg)}")
    bundle_sha = sha(bundle)
    tests = DELIVERY / "tests.stdout.txt"
    if not tests.is_file(): raise SystemExit(f"MISSING_ACTUAL_TEST_STDOUT:{tests}")
    test_output = tests.read_text(encoding="utf-8")
    test_result = next((line.strip().strip("= ").strip() for line in reversed(test_output.splitlines())
                        if line.strip().startswith("=" ) and " passed" in line), "TEST_RESULT_NOT_FOUND")
    tip = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    candidate = {
        "status": "AWAITING_PARENT_SOURCE_ACCEPTANCE", "accepted": False, "accepted_source_only": False,
        "stage_start_permitted": False, "node_execution_permitted": False,
        "runtime_started": False, "node_actions_count": 0,
        "task": "T009_TERMINAL_EV_SUMMARY", "run_id": runtime["run_id"], "run_dir": run_dir,
        "source_root": source_root, "source_manifest_sha256": source_manifest_sha,
        "upstream_source_acceptance_sha256": upstream_acceptance_sha,
        "upstream_source_acceptance_evidence": str(UPSTREAM_ACCEPTANCE),
        "upstream_source_acceptance_reference_path": upstream_reference,
        "upstream_reference_package_file": "package/UPSTREAM_SOURCE_ACCEPTANCE_REFERENCE.json",
        "upstream_reference_stage_policy": "Parent may later stage exact reference bytes at this unique path; never replace run/SOURCE_ACCEPTANCE.json.",
        "terminal_parent_acceptance_path": terminal_acceptance,
        "parent_acceptance_sha256": None,
        "parent_marker_status": "PARENT_MUST_CREATE_NEW_MARKER_AND_SUPPLY_ITS_WHOLE_FILE_SHA256",
        "collector_sha256": runtime["package"]["collector_sha256"], "owner_sha256": runtime["package"]["owner_sha256"],
        "terminal_helper_sha256": helper_sha, "captured_processes": identities,
        "delivery_manifest_sha256": manifest_sha, "bundle_sha256": bundle_sha,
        "worktree_tip": tip,
    }
    write_json(DELIVERY / "SOURCE_ACCEPTANCE_CANDIDATE.json", candidate)
    delivery = {
        "task": "T009_TERMINAL_EV_SUMMARY_LUNA7", "status": "PREPARED_NOT_STARTED",
        "accepted": False, "runtime_started": False, "node_actions_count": 0,
        "worktree_tip": tip, "terminal_helper_sha256": helper_sha,
        "source_manifest_sha256_required_at_runtime": source_manifest_sha,
        "delivery_manifest_sha256": manifest_sha, "bundle_sha256": bundle_sha,
        "tests": {"result": test_result, "stdout_sha256": sha(tests)},
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    write_json(DELIVERY / "delivery.json", delivery)
    report = f'''[DONE] T009 terminal EV summary Luna high source-only candidate

实现已在独立分支 `{subprocess.check_output(["git", "branch", "--show-current"], cwd=REPO, text=True).strip()}` 的提交 `{tip}`；helper SHA256 `{helper_sha}`。仅使用 Python 标准库，CLI 无 bypass 开关，验证新 terminal marker 整文件 SHA，以及 marker 显式绑定的唯一上游 acceptance reference path/SHA；原 `run/SOURCE_ACCEPTANCE.json` 从不作为依赖或写入目标。bundle 内含本机原件逐字节 SHA 核对过的 `UPSTREAM_SOURCE_ACCEPTANCE_REFERENCE.json`，未来如获批准只能stage至该唯一引用路径。builder 同时将外置原件整 SHA、可用字段与 stage runtime_state 的 source manifest/collector/owner/source commit 绑定。CLI 再核全量 source manifest、collector/owner/helper SHA、6 个 PID/start_ticks/boot_id；owner 必须 STOPPED，P4 不存在且根盘使用率不高于 85%。

父验收 SHA 与完整 source closure 通过之前不会 inventory/read collector raw。输入严格为 collector 的四个已确认 JSONL；拒绝 symlink、缺文件、损坏 JSON、进程 identity 未知/仍活跃和前后 inode/size/mtime/SHA 变化。额外普通输出（含现存 summary）忽略。Summary 明确将采集器未保存的 API 订单/open eligibility 分母、独立 valid-start、未提供 parentHash 链、净正及早填证明写为 Unknown；gross 按 quote-required 标量重算并把上游 flag 单列诊断。源码证据显示 Fill 只在当前评价块/hash同步查询，raw Fill block/tx未单独落盘，因此仅报告同当前块关系与“早于本机观察回执”诊断，不能认证交易先后。n<5 为 DEGENERATE 并排除总判。

实际验证：{test_result}；完整输出见 `tests.stdout.txt`。测试用外置 pytest basetemp 和 mock process/guard 注入，没有 CLI 测试 bypass。source-only 包与 candidate 已生成，`accepted=false`、`runtime_started=false`、`node_actions_count=0`；未 stage、未 SSH、未运行节点程序。

父级重点复核：接受前确认 `source_manifest_sha256_required_at_runtime` 与 run 所附 parent-accepted manifest 完全一致，stage reference bytes 至 `upstream_source_acceptance_reference_path`，并在另一个唯一路径写新 terminal marker，二者均按指定whole-file SHA绑定。原 `SOURCE_ACCEPTANCE.json` 保持完整且不读写。当前 candidate 明确未签署。
'''
    (DELIVERY / "REPORT.md").write_text(report, encoding="utf-8")
    print(json.dumps({"delivery": str(DELIVERY), "worktree_tip": tip, "helper_sha256": helper_sha,
                      "bundle_sha256": bundle_sha, "source_manifest_sha256": source_manifest_sha,
                      "accepted": False, "runtime_started": False, "node_actions_count": 0}, sort_keys=True))

if __name__ == "__main__":
    main()
