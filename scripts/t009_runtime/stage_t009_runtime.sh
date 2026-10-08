#!/usr/bin/env bash
# stage_t009_runtime.sh -- Stage T009 Shadowfill Runtime on node /data partition
set -euo pipefail

DEST_DIR="/data/census_work/T009_shadowfill"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

echo "==> Staging T009 Shadowfill Runtime to ${DEST_DIR}..."
mkdir -p "${DEST_DIR}/bin" "${DEST_DIR}/config" "${DEST_DIR}/logs"

# Copy python runtime
cp "${SRC_DIR}/tools/chain_census/t009_shadowfiller.py" "${DEST_DIR}/bin/t009_shadowfiller.py"
chmod +x "${DEST_DIR}/bin/t009_shadowfiller.py"

# Copy 347 explicit standard catalog
if [ -f "${SRC_DIR}/config/primary_explicit_standard_v3_catalog.json" ]; then
    cp "${SRC_DIR}/config/primary_explicit_standard_v3_catalog.json" "${DEST_DIR}/config/primary_explicit_standard_v3_catalog.json"
fi

echo "==> Validating Python syntax..."
python3 -m py_compile "${DEST_DIR}/bin/t009_shadowfiller.py"

echo "==> Stage complete."
echo "Runtime binary: ${DEST_DIR}/bin/t009_shadowfiller.py"
echo "Catalog file:   ${DEST_DIR}/config/primary_explicit_standard_v3_catalog.json"
