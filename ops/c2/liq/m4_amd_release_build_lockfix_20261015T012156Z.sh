#!/usr/bin/env bash
set -euo pipefail
umask 077
STAGE=/home/d3/mev-research/m4-amd20-release-lockfix-20261015T012156Z
ROOT=/home/d3/mev-research
export PATH="$HOME/.cargo/bin:$PATH"
export TMPDIR="$STAGE/tmp"
export CARGO_TARGET_DIR="$STAGE/target"
export CARGO_BUILD_JOBS=1
export CARGO_NET_OFFLINE=true
export ROOT_BUILD_PID=$$
cd "$STAGE"
exec 9>>"$ROOT/m4-amd20-release.flock"
flock -n 9
[[ "$(readlink -f "$STAGE")" == "$STAGE" && "$STAGE" == "$ROOT/"* ]]
[[ "$(df -P "$STAGE" | awk 'NR==2 {print $5}')" =~ ^([0-9]+)%$ ]]
[[ "${BASH_REMATCH[1]}" -lt 85 ]]
[[ "$(awk '/MemAvailable/ {print $2}' /proc/meminfo)" -ge 4194304 ]]
CARGO_REAL=$(readlink -f "$HOME/.cargo")
[[ "$CARGO_REAL" != /data && "$CARGO_REAL" != /data/* ]]
command -v timeout >/dev/null
command -v cargo >/dev/null
printf '%s  m4-source.tar.gz\n' '5aa7fcee2b9920d9fab51a531b34bc8e28c15aced56eb7cfce8b2f3fae8285c9' | sha256sum -c -
[[ ! -e source && ! -e target && ! -e tmp && ! -e out ]]
mkdir source target tmp out
[[ "$(readlink -f "$CARGO_TARGET_DIR")" == "$STAGE/target" && "$(readlink -f "$TMPDIR")" == "$STAGE/tmp" ]]
tar --keep-old-files -xzf m4-source.tar.gz
sha256sum -c SOURCE-SHA256SUMS > out/source-check.stdout
ulimit -v 4194304
printf 1000 > /proc/$$/oom_score_adj
python3 - "$STAGE" <<'META'
import pathlib,json,os,socket,datetime,sys
s=pathlib.Path(sys.argv[1]);v={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'host':socket.gethostname(),'wrapper_pid':int(os.environ['ROOT_BUILD_PID']),'source_archive_sha256':'5aa7fcee2b9920d9fab51a531b34bc8e28c15aced56eb7cfce8b2f3fae8285c9','manifest_file_count':199,'jobs':1,'virtual_kib':4194304,'offline':True,'locked':True,'profile':'release'}
v['startticks']=pathlib.Path('/proc/'+str(v['wrapper_pid'])+'/stat').read_text().rsplit(')',1)[1].split()[19]
with (s/'out/start.json').open('x') as f:json.dump(v,f,indent=2)
META
set +e
nice -n 10 timeout -k 10s 720s cargo build --offline --locked --release -j 1 --bin m4-g1-trigger-prefix --manifest-path source/rh_preexec/Cargo.toml > out/build.stdout 2> out/build.stderr
rc=$?
set -e
printf '%s\n' "$rc" > out/build.exit
python3 - "$STAGE" "$rc" <<'END'
import pathlib,json,sys,hashlib,datetime
s=pathlib.Path(sys.argv[1]);rc=int(sys.argv[2]);b=s/'target/release/m4-g1-trigger-prefix';v={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'exit':rc,'binary_exists':b.is_file(),'binary_sha256':hashlib.sha256(b.read_bytes()).hexdigest() if rc==0 and b.is_file() else None,'compile_only':True,'replayed':False}
with (s/'out/result.json').open('x') as f:json.dump(v,f,indent=2)
END
exit "$rc"
