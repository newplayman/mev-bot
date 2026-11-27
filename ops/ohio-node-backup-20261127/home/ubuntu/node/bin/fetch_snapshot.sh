#!/bin/bash
set -o pipefail
B="https://robinhood-snapshots.offchainlabs.com/robinhood%20chain/2026-10-25-b27da3e0"
C=$((512*1024*1024)); P=16; T=/data/chunks
mkdir -p "$T" /data/nitro/rh
rm -rf "$T"/*
echo "start $(date -u +%FT%TZ) [16 concurrency, 512MB chunk]"
{ /home/ubuntu/node/bin/pstream.sh "$B/full-path.tar.part0000" 536870912000 $C $P $T | tee >(sha256sum > /data/part0000.sha256) || exit 1
  /home/ubuntu/node/bin/pstream.sh "$B/full-path.tar.part0001" 536870912000 $C $P $T | tee >(sha256sum > /data/part0001.sha256) || exit 1
  /home/ubuntu/node/bin/pstream.sh "$B/full-path.tar.part0002" 32506685440 $C $P $T | tee >(sha256sum > /data/part0002.sha256) || exit 1
} | tar -x -C /data/nitro/rh
rc=$?
sleep 5
echo "tar rc=$rc end $(date -u +%FT%TZ)"
echo "expect 8e578669c9e430c9cd1a40ba7aa15773ff2bd949452349417b0ae7e75482701a"; cat /data/part0000.sha256
echo "expect 4b8f1bbc9e41ac9ec631fdd17c9be4a46a8b6f6afc51cae3c99d158ca9bae3b1"; cat /data/part0001.sha256
echo "expect cc777968160691308710b4b9b3605ff291bd0a051af50f5401463139a1788bd9"; cat /data/part0002.sha256
echo DONE > /data/snapshot.done.$rc
exit $rc
