#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 2 ]; then
    echo "Usage: $0 <DIR> <OUTJSONL>"
    echo "Example: $0 /home/ubuntu/hotpath/jbench/ /home/ubuntu/hotpath/jbench/matrix_ebs.jsonl"
    exit 1
fi

DIR="$1"
OUTJSONL="$2"

mkdir -p "$DIR"
mkdir -p "$(dirname "$OUTJSONL")"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="${RH_JBENCH_BIN:-$SCRIPT_DIR/target/release/rh-journal-bench}"

if [ ! -f "$BIN" ]; then
    echo "[run_matrix] Binary $BIN not found, building..."
    (cd "$SCRIPT_DIR" && cargo build --release)
fi

CMD_PREFIX=()
if command -v nice >/dev/null 2>&1; then
    CMD_PREFIX+=(nice -n 19)
fi

MODES=(
    "fdatasync"
    "fsync"
    "odsync"
    "none"
    "prezero_fdatasync"
    "prezero_odsync"
    "odirect_dsync"
)
INTERVALS=(20 0)
BG_RATES=(0 50)
RECORDS=2000
SLOT_BYTES=4096

echo "================================================================================"
echo " Starting benchmark matrix"
echo " Target directory: $DIR"
echo " Output JSONL:     $OUTJSONL"
echo " Binary path:      $BIN"
echo " Modes:            ${MODES[*]}"
echo " Intervals (ms):   ${INTERVALS[*]}"
echo " BG rates (MB/s):  ${BG_RATES[*]}"
echo " Records:          $RECORDS"
echo " Slot bytes:       $SLOT_BYTES"
echo " Prefix:           ${CMD_PREFIX[*]:-(none)}"
echo "================================================================================"

echo "Disk space before matrix run:"
df -h "$DIR"
echo ""

TOTAL_RUNS=$(( ${#MODES[@]} * ${#INTERVALS[@]} * ${#BG_RATES[@]} ))
CURRENT_RUN=0

for mode in "${MODES[@]}"; do
    for interval in "${INTERVALS[@]}"; do
        for bg in "${BG_RATES[@]}"; do
            CURRENT_RUN=$(( CURRENT_RUN + 1 ))
            TIMESTAMP="$(date +%s%N 2>/dev/null || date +%s)"
            BASE_PATH="$DIR/bench_${mode}_i${interval}_bg${bg}_${TIMESTAMP}_$$"

            echo "[$CURRENT_RUN/$TOTAL_RUNS] Running mode=$mode interval=${interval}ms bg=${bg}MB/s..."

            RUN_STATUS=0
            "${CMD_PREFIX[@]}" "$BIN" \
                --path "$BASE_PATH" \
                --records "$RECORDS" \
                --slot-bytes "$SLOT_BYTES" \
                --interval-ms "$interval" \
                --bg-writer-mbps "$bg" \
                --bg-file-mb 2048 \
                --min-free-gb 10 \
                --modes "$mode" \
                --append-jsonl "$OUTJSONL" || RUN_STATUS=$?

            if [ "$RUN_STATUS" -ne 0 ]; then
                echo "  -> Notice: run exited with code $RUN_STATUS (unsupported or error)"
            fi

            # Clean up the benchmark mode file
            rm -f "$BASE_PATH" "$BASE_PATH.$mode"
        done
    done
done

echo ""
echo "Disk space after matrix run:"
df -h "$DIR"
echo ""

echo "================================================================================"
echo " Matrix execution finished. Analyzing results from $OUTJSONL..."
echo "================================================================================"

python3 - "$OUTJSONL" << 'EOF'
import sys
import json
from collections import defaultdict

jsonl_file = sys.argv[1]
records = []

try:
    with open(jsonl_file, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                records.append(data)
            except Exception as e:
                print(f"[警告] 解析 JSON 行失败: {e}: {line}")
except Exception as e:
    print(f"[错误] 无法读取文件 {jsonl_file}: {e}")
    sys.exit(1)

if not records:
    print("无法折算，原因是 输入文件未包含任何有效记录。")
    sys.exit(0)

# 1. 打印详细汇总表
print(f"\n{'-'*135}")
print(f"{'Mode':<18} {'Int(ms)':<8} {'BG(MB/s)':<9} {'Achieved':<10} {'n':<6} {'p50(µs)':<9} {'p90(µs)':<9} {'p99(µs)':<9} {'p999(µs)':<10} {'max(µs)':<9} {'FS':<14} {'Device':<16} {'Status':<10}")
print(f"{'-'*135}")

degenerate_records = []
valid_records = []

for r in records:
    mode = r.get("mode", "unknown")
    interval = r.get("interval_ms", 0)
    bg = r.get("bg_writer_mbps", 0)
    achieved = r.get("bg_writer_achieved_mbps", 0.0)
    n = r.get("n", 0)
    p50 = r.get("p50_us", r.get("p50", 0.0))
    p90 = r.get("p90_us", r.get("p90", 0.0))
    p99 = r.get("p99_us", r.get("p99", 0.0))
    p999 = r.get("p999_us", r.get("p999", 0.0))
    max_v = r.get("max_us", r.get("max", 0.0))
    fs = r.get("filesystem_type", "unknown")
    dev = r.get("device", "unknown")
    is_degen = r.get("degenerate", False) or n < 30

    status = "DEGENERATE" if is_degen else "OK"
    if is_degen:
        degenerate_records.append(r)
    else:
        valid_records.append(r)

    print(f"{mode:<18} {interval:<8} {bg:<9} {achieved:<10.1f} {n:<6} {p50:<9.2f} {p90:<9.2f} {p99:<9.2f} {p999:<10.2f} {max_v:<9.2f} {fs:<14} {dev:<16} {status:<10}")

print(f"{'-'*135}\n")

# 2. 退化项自检
if degenerate_records:
    print(f"[退化项自检] 发现 {len(degenerate_records)} 个退化档位 (n < 30 或 degenerate=true)，已排除出判据裁决：")
    for d in degenerate_records:
        reason_msg = f", 原因: {d.get('reason')}" if d.get('reason') else ""
        print(f"  - 模式: {d.get('mode')}, interval: {d.get('interval_ms')}ms, bg: {d.get('bg_writer_mbps')}MB/s, 样本量 n: {d.get('n')}{reason_msg}")
else:
    print("[退化项自检] 全部档位样本量均达标 (n >= 30)，无退化项。")

# 3. D7 介质决策规则核算 (EBS vs NVMe)
print("\n--- D7 介质决策判据核算 ---")
# 判断记录中是否包含 EBS 与 NVMe 来源
ebs_runs = [r for r in valid_records if "nvme" not in r.get("device", "").lower() or "ebs" in r.get("path", "").lower() or "jbench" in r.get("path", "").lower()]
nvme_runs = [r for r in valid_records if "hotpath_tmp" in r.get("path", "").lower() or ("nvme" in r.get("device", "").lower() and "ebs" not in r.get("path", "").lower() and "jbench" not in r.get("path", "").lower())]

devices_seen = sorted(list(set(r.get("device", "unknown") for r in records)))
paths_seen = sorted(list(set(r.get("path", "unknown") for r in records)))

if ebs_runs and nvme_runs:
    best_ebs = min(ebs_runs, key=lambda x: x.get("p99_us", x.get("p99", float("inf"))))
    best_nvme = min(nvme_runs, key=lambda x: x.get("p99_us", x.get("p99", float("inf"))))
    ebs_p99 = best_ebs.get("p99_us", best_ebs.get("p99", 0.0))
    nvme_p99 = best_nvme.get("p99_us", best_nvme.get("p99", 0.0))
    diff_us = ebs_p99 - nvme_p99

    if diff_us >= 500.0:
        verdict = f"满足准则 (a)（比 EBS 省 ≥ 500.00 µs，实际省 {diff_us:.2f} µs）"
    else:
        gap = 500.0 - diff_us
        verdict = f"不满足准则 (a)（实际缩减 {diff_us:.2f} µs，距离 500.00 µs 阈值差 {gap:.2f} µs）"

    print(f"EBS 最佳模式: {best_ebs.get('mode')} (p99={ebs_p99:.2f} µs, device={best_ebs.get('device')})")
    print(f"NVMe 最佳模式: {best_nvme.get('mode')} (p99={nvme_p99:.2f} µs, device={best_nvme.get('device')})")
    print(f"差值计算 (EBS_best - NVMe_best): {diff_us:.2f} µs -> 结论: {verdict}")
else:
    print(f"无法折算 EBS vs NVMe 差值，原因是 当前输入未同时包含 EBS 与 NVMe 两个介质的数据（当前设备: {devices_seen}）。")

# 4. D8 后台写入干扰核算 (bg 0 vs bg 50)
print("\n--- D8 后台写入干扰核算 (bg=0 vs bg=50) ---")
modes_seen = sorted(list(set(r.get("mode") for r in valid_records)))
intervals_seen = sorted(list(set(r.get("interval_ms") for r in valid_records)))

for m in modes_seen:
    for intv in intervals_seen:
        r0 = [r for r in valid_records if r.get("mode") == m and r.get("interval_ms") == intv and r.get("bg_writer_mbps") == 0]
        r50 = [r for r in valid_records if r.get("mode") == m and r.get("interval_ms") == intv and r.get("bg_writer_mbps") == 50]
        if r0 and r50:
            p99_0 = r0[0].get("p99_us", r0[0].get("p99", 0.0))
            p99_50 = r50[0].get("p99_us", r50[0].get("p99", 0.0))
            delta = p99_50 - p99_0
            if p99_0 > 0.001:
                ratio = (delta / p99_0) * 100.0
                ratio_str = f"变动率 {ratio:+.1f}%"
            else:
                ratio_str = "基数接近0无法折算百分比"
            change_desc = f"增加 {delta:.2f} µs" if delta > 0 else (f"减少 {-delta:.2f} µs" if delta < 0 else "持平 (0.00 µs)")
            print(f"模式 {m:<18} (interval={intv}ms): bg=0 p99={p99_0:.2f} µs, bg=50 p99={p99_50:.2f} µs -> 差值: {change_desc} ({ratio_str})")
        else:
            print(f"模式 {m:<18} (interval={intv}ms): 无法折算干扰差值，原因是 缺少对应 bg 档位数据。")

# 5. 落盘模式横向对比 (prezero 优化对比)
print("\n--- 落盘模式横向对比 (新模式 vs 旧模式) ---")
comparisons = [
    ("prezero_fdatasync", "fdatasync"),
    ("prezero_odsync", "odsync"),
    ("odirect_dsync", "odsync"),
]

for new_m, old_m in comparisons:
    for intv in [20, 0]:
        for bg in [0, 50]:
            r_new = [r for r in valid_records if r.get("mode") == new_m and r.get("interval_ms") == intv and r.get("bg_writer_mbps") == bg]
            r_old = [r for r in valid_records if r.get("mode") == old_m and r.get("interval_ms") == intv and r.get("bg_writer_mbps") == bg]
            if r_new and r_old:
                p99_n = r_new[0].get("p99_us", r_new[0].get("p99", 0.0))
                p99_o = r_old[0].get("p99_us", r_old[0].get("p99", 0.0))
                delta = p99_n - p99_o
                desc = f"降低 {-delta:.2f} µs" if delta < 0 else (f"升高 {delta:.2f} µs" if delta > 0 else "持平 (0.00 µs)")
                print(f"(interval={intv}ms, bg={bg}MB/s): {new_m} ({p99_n:.2f} µs) 相比 {old_m} ({p99_o:.2f} µs) -> {desc}")
            else:
                print(f"(interval={intv}ms, bg={bg}MB/s): 无法折算 {new_m} vs {old_m}，原因是 缺少对比样本。")

print(f"\n{'='*135}\n")
EOF
